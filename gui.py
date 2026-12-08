import math
import os
import random
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple

# Enable native per-monitor DPI awareness on Windows BEFORE Tk or SDL creates
# any window so Windows does not blurry-stretch the game at 125% / 150% scaling.
if sys.platform == "win32":
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

from handelers import KeyboardHandler
from human_snake import HumanSnake
from aisnake import AISnake
from game_map import Map
from game_controller import DuelGameController, MultiGameController
from network import (DEFAULT_PORT, MAX_PLAYERS, LanClient, LanServer,
                     RemoteGame, local_ip, snapshot)

# Camera control is optional: the game must still start (and keyboard play must
# still work) on a machine without OpenCV / MediaPipe or without a webcam.
try:
    from hand_tracking import HandTrackingHandler
except Exception as error:  # ImportError, or a broken native dependency
    HandTrackingHandler = None
    print(f"Hand tracking disabled: {error}", file=sys.stderr)

Position = Tuple[int, int]
DIRECTIONS = {
    "UP": (0, -1),
    "DOWN": (0, 1),
    "LEFT": (-1, 0),
    "RIGHT": (1, 0),
}


class CombinedInputHandler:
    """Use hand tracking first, then fall back to the keyboard."""

    def __init__(self, *handlers, on_direction=None):
        self.handlers = handlers
        self.on_direction = on_direction

    def get_direction(self):
        for idx, handler in enumerate(self.handlers):
            direction = handler.get_direction()
            if direction is not None:
                if self.on_direction is not None:
                    self.on_direction(
                        direction,
                        "hand" if idx == 0 and len(self.handlers) > 1 else "key",
                    )
                return direction
        return None


# ---------------------------------------------------------------------------
# Embedded Hand Tracker (renders inside the Pygame sidebar — no floating window)
# ---------------------------------------------------------------------------
if HandTrackingHandler is not None:
    class _EmbeddedHandTracker(HandTrackingHandler):
        """Extends HandTrackingHandler to stream mirrored frames into Pygame UI."""

        def __init__(self, camera_index=0, threshold=0.10):
            self._frame_lock = threading.Lock()
            self._latest_rgb = None
            self.camera_status = "Starting camera..."
            self.live_direction: Optional[str] = None
            super().__init__(camera_index=camera_index, threshold=threshold)

        def get_latest_frame(self):
            with self._frame_lock:
                return self._latest_rgb

        def detect_hand(self):
            import cv2
            import mediapipe as mp

            # Prefer DirectShow on Windows (opens in ~0.6s instead of ~14s MSMF)
            cap = None
            if sys.platform == "win32":
                cap = cv2.VideoCapture(self.camera_index, cv2.CAP_DSHOW)
                if not cap.isOpened():
                    cap.release()
                    cap = None
            if cap is None:
                cap = cv2.VideoCapture(self.camera_index)

            if not cap.isOpened():
                self.camera_status = "Webcam not found"
                return

            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
            self.camera_status = "Live"

            mp_hands = mp.solutions.hands
            mp_draw = mp.solutions.drawing_utils
            lm_style = mp_draw.DrawingSpec(color=(110, 231, 183), thickness=2, circle_radius=2)
            conn_style = mp_draw.DrawingSpec(color=(52, 211, 153), thickness=2)

            try:
                with mp_hands.Hands(
                    max_num_hands=1,
                    min_detection_confidence=0.7,
                    min_tracking_confidence=0.7,
                ) as hands:
                    while not self.stop_event.is_set():
                        success, frame = cap.read()
                        if not success or frame is None:
                            time.sleep(0.02)
                            continue

                        frame = cv2.flip(frame, 1)
                        rgb_in = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        h, w, _ = frame.shape
                        results = hands.process(rgb_in)

                        # Draw subtle center dead-zone guide box on preview
                        x1 = int((0.5 - self.threshold) * w)
                        y1 = int((0.5 - self.threshold) * h)
                        x2 = int((0.5 + self.threshold) * w)
                        y2 = int((0.5 + self.threshold) * h)
                        cv2.rectangle(frame, (x1, y1), (x2, y2), (72, 98, 138), 1)
                        cv2.line(frame, (w // 2 - 8, h // 2), (w // 2 + 8, h // 2), (72, 98, 138), 1)
                        cv2.line(frame, (w // 2, h // 2 - 8), (w // 2, h // 2 + 8), (72, 98, 138), 1)

                        direction = None
                        if results.multi_hand_landmarks:
                            hand = results.multi_hand_landmarks[0]
                            mp_draw.draw_landmarks(
                                frame, hand, mp_hands.HAND_CONNECTIONS, lm_style, conn_style
                            )

                            # Index fingertip (landmark #8)
                            x = hand.landmark[8].x
                            y = hand.landmark[8].y
                            dx = x - 0.5
                            dy = y - 0.5

                            if max(abs(dx), abs(dy)) > self.threshold:
                                if abs(dx) > abs(dy):
                                    direction = "RIGHT" if dx > 0 else "LEFT"
                                else:
                                    direction = "DOWN" if dy > 0 else "UP"

                            if direction:
                                with self.lock:
                                    self.direction = direction

                            px, py = int(x * w), int(y * h)
                            dot_col = (110, 231, 183) if direction else (255, 190, 92)
                            cv2.circle(frame, (px, py), 10, dot_col, -1)
                            cv2.circle(frame, (px, py), 12, (255, 255, 255), 2)

                        self.live_direction = direction

                        rgb_out = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        with self._frame_lock:
                            self._latest_rgb = rgb_out
            finally:
                cap.release()
                self.camera_status = "Off"
else:
    _EmbeddedHandTracker = None


# ---------------------------------------------------------------------------
# Procedural Audio Engine (zero external .wav files needed)
# ---------------------------------------------------------------------------
class _SoundEngine:
    """Synthesizes clean modern arcade SFX in memory via pygame.mixer + numpy."""

    def __init__(self):
        self.enabled = True
        self.available = False
        self._sounds: Dict[str, object] = {}
        try:
            import numpy as np
            import pygame

            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=512)
            self._np = np
            self._pygame = pygame
            self._sounds["eat"] = self._make_chord([587.33, 880.0], 0.13, volume=0.22, slide=1.08)
            self._sounds["crash"] = self._make_thud(150.0, 52.0, 0.24, volume=0.28)
            self._sounds["win"] = self._make_arpeggio([523.25, 659.25, 783.99, 1046.5], 0.07, volume=0.22)
            self._sounds["click"] = self._make_chord([740.0], 0.045, volume=0.10, slide=0.92)
            self.available = True
        except Exception:
            self.available = False

    def _to_sound(self, mono):
        np = self._np
        mono = np.clip(mono, -1.0, 1.0)
        pcm = (mono * 32767).astype(np.int16)
        stereo = np.column_stack((pcm, pcm))
        return self._pygame.sndarray.make_sound(stereo)

    def _make_chord(self, freqs, duration, volume=0.2, slide=1.0):
        np = self._np
        sr = 44100
        n = int(sr * duration)
        t = np.linspace(0.0, duration, n, endpoint=False)
        env = np.minimum(1.0, t / 0.008) * np.exp(-t * (6.5 / duration))
        wave = np.zeros(n, dtype=np.float64)
        for f in freqs:
            f_end = f * slide
            phase = 2.0 * np.pi * (f * t + 0.5 * (f_end - f) * (t ** 2) / duration)
            wave += np.sin(phase)
        wave = (wave / max(len(freqs), 1)) * env * volume
        return self._to_sound(wave)

    def _make_thud(self, f_start, f_end, duration, volume=0.28):
        np = self._np
        sr = 44100
        n = int(sr * duration)
        t = np.linspace(0.0, duration, n, endpoint=False)
        env = np.exp(-t * (5.5 / duration))
        phase = 2.0 * np.pi * (f_start * t + 0.5 * (f_end - f_start) * (t ** 2) / duration)
        wave = (0.75 * np.sin(phase) + 0.25 * np.sin(2.0 * phase)) * env * volume
        return self._to_sound(wave)

    def _make_arpeggio(self, freqs, note_dur, volume=0.22):
        np = self._np
        sr = 44100
        parts = []
        for idx, f in enumerate(freqs):
            dur = note_dur * (2.2 if idx == len(freqs) - 1 else 1.0)
            n = int(sr * dur)
            t = np.linspace(0.0, dur, n, endpoint=False)
            env = np.minimum(1.0, t / 0.006) * np.exp(-t * (4.5 / dur))
            parts.append(np.sin(2.0 * np.pi * f * t) * env * volume)
        return self._to_sound(np.concatenate(parts))

    def play(self, name: str):
        if self.available and self.enabled and name in self._sounds:
            try:
                self._sounds[name].play()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Lightweight Visual Effects (Particles & Floating Score Popups)
# ---------------------------------------------------------------------------
class _Particle:
    __slots__ = ("x", "y", "vx", "vy", "life", "max_life", "radius", "color")

    def __init__(self, x, y, vx, vy, life, radius, color):
        self.x, self.y = x, y
        self.vx, self.vy = vx, vy
        self.life = self.max_life = life
        self.radius = radius
        self.color = color


class _FloatingText:
    __slots__ = ("x", "y", "text", "life", "max_life", "color")

    def __init__(self, x, y, text, color, life=0.75):
        self.x, self.y = x, y
        self.text = text
        self.color = color
        self.life = self.max_life = life


# ---------------------------------------------------------------------------
# Crisp Native-DPI 60 FPS Pygame Frontend (drop-in replacement for TkinterUI)
# ---------------------------------------------------------------------------
class TkinterUI:
    """Native-DPI 60 FPS Pygame-CE frontend with embedded webcam PiP."""

    CELL = 34
    WIDTH, HEIGHT = 28, 20
    LEVELS = {
        "Easy": (12, 360),
        "Medium": (30, 260),
        "Hard": (55, 200),
    }
    MODES = ["Human vs AI", "Human vs Human", "LAN Host", "LAN Join"]
    LOCAL_MODE = "Human vs AI"
    PALETTES = [
        ("#6ee7b7", "#10b981"),  # Player 1: Emerald
        ("#7dd3fc", "#0ea5e9"),  # Player 2: Sky Blue
        ("#fda4af", "#f43f5e"),  # Player 3: Rose Coral
        ("#d8b4fe", "#a855f7"),  # Player 4: Violet
    ]
    _TAIL_COLORS = [
        (6, 95, 70),
        (7, 89, 133),
        (136, 19, 55),
        (88, 28, 135),
    ]

    # Theme palette (2026 Obsidian / Slate Arcade)
    _C_BG_TOP = (8, 12, 22)
    _C_BG_BOT = (13, 20, 36)
    _C_PANEL = (16, 24, 42)
    _C_PANEL_ALT = (23, 35, 60)
    _C_BORDER = (38, 54, 84)
    _C_BORDER_HI = (64, 92, 138)
    _C_BOARD_A = (11, 17, 31)
    _C_BOARD_B = (14, 22, 39)
    _C_TEXT = (242, 246, 255)
    _C_MUTED = (142, 160, 190)
    _C_ACCENT = (16, 185, 129)
    _C_ACCENT_HI = (52, 211, 153)
    _C_FOOD = (255, 180, 84)
    _C_FOOD_CORE = (255, 236, 194)
    _C_OBS_BASE = (42, 56, 84)
    _C_OBS_HI = (74, 96, 140)
    _C_OBS_SH = (20, 28, 46)
    _C_DANGER = (244, 63, 94)

    def __init__(self, root):
        self.root = root
        self.mode_value = self.LOCAL_MODE
        self.difficulty_value = "Easy"
        self.bindings = [
            {"w": "UP", "s": "DOWN", "a": "LEFT", "d": "RIGHT"},
            {"up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT"},
        ]

        # Game & network state
        self.interval = self.LEVELS[self.difficulty_value][1]
        self.hand_handler = None
        self.hand_warned = False
        self.server = None
        self.client = None
        self.remote = None
        self.slot_clients = []
        self.keyboards: List[KeyboardHandler] = []
        self.you: Optional[int] = None
        self.last_host = ""
        self.last_hand_sent = None
        self.client_keys = KeyboardHandler()
        self.game = None

        # 60 FPS interpolation & visual juice state
        self._prev_bodies: List[List[Position]] = []
        self._prev_scores: List[int] = []
        self._prev_alive: List[bool] = []
        self._prev_state: str = ""
        self._last_tick_time = time.perf_counter()
        self._last_net_poll = time.perf_counter()
        self._particles: List[_Particle] = []
        self._floats: List[_FloatingText] = []
        self._shake_until = 0.0
        self._shake_mag = 0.0
        self._last_dir_indicator: Optional[str] = None
        self._last_dir_source: str = ""
        self._last_dir_time = 0.0

        # UI modal & toast state
        self._modal: Optional[str] = None  # None | "join" | "controls"
        self._join_text = ""
        self._join_error = ""
        self._ctrl_pending: List[Dict[str, str]] = []
        self._ctrl_capture: Optional[Tuple[int, str]] = None
        self._ctrl_notice = ""
        self._toast_text = ""
        self._toast_until = 0.0
        self._running = True

        # Cached camera rounded-corner mask
        self._cam_mask = None
        self._cam_mask_size = (0, 0)

        # Hide Tkinter root and run Pygame loop cleanly inside main.py's mainloop()
        if self.root is not None:
            self.root.withdraw()
            self.root.after(0, self._launch_and_exit)

    # ------------------------------------------------------------------
    # Lifecycle bridge for main.py
    # ------------------------------------------------------------------
    def _launch_and_exit(self):
        try:
            self._run_pygame()
        finally:
            self._cleanup()
            if self.root is not None:
                try:
                    self.root.quit()
                    self.root.destroy()
                except Exception:
                    pass

    def _cleanup(self):
        self.stop_network()
        if self.hand_handler is not None:
            try:
                self.hand_handler.stop()
            except Exception:
                pass
            self.hand_handler = None
        try:
            import pygame
            if pygame.get_init():
                pygame.quit()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Helpers: native screen sizing, anti-aliased drawing, key mapping
    # ------------------------------------------------------------------
    def _compute_layout(self):
        """Pick native-DPI pixel metrics so the window is razor-sharp and fits any laptop."""
        pg = self._pg
        info = pg.display.Info()
        desk_w = info.current_w if info.current_w > 0 else 1920
        desk_h = info.current_h if info.current_h > 0 else 1080

        # Adapt scale cleanly: 1080p+ gets crisp CELL=36 (1524x844), smaller displays scale down cleanly
        if desk_w >= 1750 and desk_h >= 960:
            self.CELL = 36
            self._PAD = 24
            self._TOP_H = 66
            self._SIDEBAR_W = 430
            self._GAP = 22
            self._ui_scale = 1.0
        elif desk_w >= 1450 and desk_h >= 820:
            self.CELL = 32
            self._PAD = 20
            self._TOP_H = 60
            self._SIDEBAR_W = 380
            self._GAP = 18
            self._ui_scale = 0.92
        else:
            self.CELL = 26
            self._PAD = 16
            self._TOP_H = 52
            self._SIDEBAR_W = 320
            self._GAP = 16
            self._ui_scale = 0.80

        board_w = self.WIDTH * self.CELL
        board_h = self.HEIGHT * self.CELL
        self._win_w = self._PAD + board_w + self._GAP + self._SIDEBAR_W + self._PAD
        self._win_h = self._TOP_H + self._PAD + board_h + self._PAD
        self._board_rect = pg.Rect(self._PAD, self._TOP_H + self._PAD // 2, board_w, board_h)
        self._sidebar_x = self._board_rect.right + self._GAP

    @staticmethod
    def _hex_to_rgb(value: str) -> Tuple[int, int, int]:
        h = value.lstrip("#")
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

    @staticmethod
    def _lerp_color(a: Tuple[int, int, int], b: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
        t = max(0.0, min(1.0, t))
        return (
            int(a[0] + (b[0] - a[0]) * t),
            int(a[1] + (b[1] - a[1]) * t),
            int(a[2] + (b[2] - a[2]) * t),
        )

    def _aa_circle(self, surf, color, x: int, y: int, radius: int):
        """Draw a smooth anti-aliased filled circle using pygame.gfxdraw."""
        r = max(1, int(radius))
        self._gfx.filled_circle(surf, int(x), int(y), r, color)
        self._gfx.aacircle(surf, int(x), int(y), r, color)

    def _pygame_key_to_name(self, key_code: int) -> Optional[str]:
        pg = self._pg
        special = {
            pg.K_UP: "up",
            pg.K_DOWN: "down",
            pg.K_LEFT: "left",
            pg.K_RIGHT: "right",
            pg.K_SPACE: "space",
            pg.K_ESCAPE: "escape",
            pg.K_RETURN: "return",
            pg.K_KP_ENTER: "return",
        }
        if key_code in special:
            return special[key_code]
        name = pg.key.name(key_code).strip().lower()
        if len(name) == 1 and name.isalnum():
            return name
        if name.startswith("[") and name.endswith("]") and len(name) == 3:
            return name[1]
        return name if name else None

    def _record_input_feedback(self, direction: str, source: str):
        self._last_dir_indicator = direction
        self._last_dir_source = source
        self._last_dir_time = time.perf_counter()

    def _show_toast(self, text: str, duration: float = 4.0):
        self._toast_text = text
        self._toast_until = time.perf_counter() + duration

    # ------------------------------------------------------------------
    # Camera lifecycle (embedded inside the Pygame sidebar)
    # ------------------------------------------------------------------
    def want_camera(self):
        return self.mode_value != "Human vs Human"

    def update_camera(self):
        if not self.want_camera():
            if self.hand_handler is not None:
                self.hand_handler.stop()
                self.hand_handler = None
            return
        if self.hand_handler is None and _EmbeddedHandTracker is not None:
            try:
                self.hand_handler = _EmbeddedHandTracker()
            except Exception as error:
                if not self.hand_warned:
                    print(f"Hand tracking unavailable: {error}", file=sys.stderr)
                    self.hand_warned = True

    def local_input(self, keyboard):
        if self.hand_handler is None:
            return CombinedInputHandler(keyboard, on_direction=self._record_input_feedback)
        return CombinedInputHandler(
            self.hand_handler, keyboard, on_direction=self._record_input_feedback
        )

    # ------------------------------------------------------------------
    # World & Mode setup (matches original game rules & LAN protocol)
    # ------------------------------------------------------------------
    def stop_network(self):
        if self.server is not None:
            self.server.stop()
        if self.client is not None:
            self.client.close()
        self.server = self.client = self.remote = None
        self.slot_clients = []

    def spawn_points(self):
        y, w = self.HEIGHT // 2, self.WIDTH
        return [
            ([(5, y - 3), (4, y - 3), (3, y - 3)], "RIGHT"),
            ([(w - 6, y + 3), (w - 5, y + 3), (w - 4, y + 3)], "LEFT"),
            ([(5, y + 3), (4, y + 3), (3, y + 3)], "RIGHT"),
            ([(w - 6, y - 3), (w - 5, y - 3), (w - 4, y - 3)], "LEFT"),
        ]

    def make_world(self, bodies, count):
        world = Map(self.WIDTH, self.HEIGHT)
        safe = set()
        for body in bodies:
            x, sy = body[0]
            safe.update(
                (sx, yy)
                for sx in range(x - 4, x + 5)
                for yy in range(sy - 2, sy + 3)
            )
        occupied = [cell for body in bodies for cell in body]
        world.generate_obstacles(count, set(occupied) | safe)
        world.respawn_food(occupied)
        return world

    def _reset_visual_tracking(self):
        self._particles.clear()
        self._floats.clear()
        self._shake_until = 0.0
        self._last_tick_time = time.perf_counter()
        if self.game is not None:
            self._prev_bodies = [list(s.get_body()) for s in self.game.snakes]
            self._prev_scores = list(self.game.scores)
            self._prev_alive = list(getattr(self.game, "alive", [True] * len(self.game.snakes)))
            self._prev_state = self.game.state
        else:
            self._prev_bodies, self._prev_scores, self._prev_alive, self._prev_state = [], [], [], ""

    def setup_mode(self, new_mode: Optional[str] = None):
        if new_mode is not None:
            self.mode_value = new_mode
        self.stop_network()
        mode = self.mode_value
        if mode == "LAN Host":
            try:
                self.server = LanServer(DEFAULT_PORT)
                self.server.start()
            except OSError as error:
                self.fall_back(f"Could not host on port {DEFAULT_PORT}: {error}")
                return
        elif mode == "LAN Join":
            self._open_join_modal()
            return
        self.restart()

    def fall_back(self, text: Optional[str] = None):
        self.stop_network()
        if text:
            self._show_toast(text, 5.0)
        self.mode_value = self.LOCAL_MODE
        self.restart()

    def restart(self):
        if self.client is not None:
            self._show_toast("Only the host can restart the round.", 2.5)
            return
        self.update_camera()
        count, self.interval = self.LEVELS[self.difficulty_value]
        mode = self.mode_value
        specs = self.spawn_points()
        self.you = None

        if mode == "LAN Host":
            self.restart_lan_host(specs, count)
        else:
            bodies = [specs[0][0], specs[1][0]]
            if mode == "Human vs AI":
                self.keyboards = [KeyboardHandler(self.bindings[0])]
                first = HumanSnake(bodies[0], self.local_input(self.keyboards[0]))
                second = AISnake(bodies[1], "LEFT")
                names = ("Player 1", "AI")
            else:
                self.keyboards = [KeyboardHandler(keys) for keys in self.bindings]
                first = HumanSnake(bodies[0], self.keyboards[0])
                second = HumanSnake(bodies[1], self.keyboards[1], "LEFT")
                names = ("Player 1", "Player 2")
            world = self.make_world(bodies, count)
            self.game = DuelGameController([first, second], world, names)
            self.you = 0

        self._reset_visual_tracking()

    def restart_lan_host(self, specs, count):
        self.server.changed.clear()
        clients = self.server.clients()[:MAX_PLAYERS - 1]
        self.slot_clients = [None] + clients
        for client in self.server.clients():
            client.slot = -1
            client.input.clear()
        for slot, client in enumerate(clients, 1):
            client.slot = slot

        self.keyboards = [KeyboardHandler()]
        snakes = [HumanSnake(specs[0][0], self.local_input(self.keyboards[0]), specs[0][1])]
        for slot, client in enumerate(clients, 1):
            body, direction = specs[slot]
            snakes.append(HumanSnake(body, client.input, direction))

        world = self.make_world([specs[i][0] for i in range(len(snakes))], count)
        self.game = MultiGameController(snakes, world)
        self.you = 0
        players = len(snakes)
        self.game.message = (
            f"Lobby: {players}/{MAX_PLAYERS} players ready. Press Space or click Start."
            if players > 1 else
            "Waiting for players to join over LAN..."
        )
        self.broadcast(assign=True)

    def broadcast(self, assign=False):
        if self.server is None:
            return
        if assign:
            for client in self.server.clients():
                client.send({"type": "assign", "slot": client.slot})
        self.server.broadcast(snapshot(self.game))

    def sync_lobby(self):
        if not self.server.changed.is_set():
            return False
        self.server.changed.clear()
        if self.game.state == "READY":
            self.restart()
            return True
        for slot, client in enumerate(self.slot_clients):
            if client is not None and not client.connected and self.game.alive[slot]:
                self.game.eliminate(slot, f"{self.game.names[slot]} disconnected.")
        return False

    def _open_join_modal(self):
        self._modal = "join"
        self._join_text = self.last_host or "127.0.0.1"
        self._join_error = ""

    def _submit_join(self):
        raw = self._join_text.strip()
        if not raw:
            self._join_error = "Enter a host IP address (e.g. 192.168.1.20)."
            return
        self.last_host = raw
        host, _, port_text = raw.partition(":")
        try:
            port = int(port_text) if port_text else DEFAULT_PORT
            if not 0 < port < 65536:
                raise ValueError
        except ValueError:
            self._join_error = "Port must be between 1 and 65535."
            return
        client = LanClient()
        try:
            client.connect(host, port)
        except OSError as error:
            self._join_error = f"Cannot connect to {host}:{port} ({error})"
            return
        self.client = client
        self._modal = None
        self.update_camera()
        self.remote = RemoteGame()
        self.game = self.remote
        self.you = None
        self._reset_visual_tracking()
        self._show_toast(f"Connected to {host}:{port}", 3.0)

    def _poll_lan_client(self):
        if self.client is None:
            return
        changed = False
        prev_bodies = [list(s.get_body()) for s in self.game.snakes] if self.game else []
        prev_scores = list(self.game.scores) if self.game else []
        prev_food = self.game.map.get_food() if self.game else None
        prev_state = self.game.state if self.game else ""
        for message in self.client.poll():
            kind = message.get("type")
            if kind == "state":
                if (message.get("w"), message.get("h")) != (self.WIDTH, self.HEIGHT):
                    self.fall_back("Host uses a different board size.")
                    return
                self.remote.apply(message)
                changed = True
            elif kind == "assign":
                slot = message.get("slot", -1)
                self.you = slot if slot >= 0 else None
            elif kind == "full":
                self.fall_back(f"Lobby is full (max {MAX_PLAYERS} players).")
                return
            elif kind == "closed":
                self.fall_back("Disconnected from the host.")
                return
        if self.hand_handler is not None:
            direction = self.hand_handler.get_direction()
            if direction is not None and direction != self.last_hand_sent:
                self.last_hand_sent = direction
                self._record_input_feedback(direction, "hand")
                self.client.send_direction(direction)
        if changed:
            self._prev_bodies = prev_bodies
            self._last_tick_time = time.perf_counter()
            self._trigger_feedback(prev_scores, prev_food, prev_bodies, prev_state)

    def pause(self):
        if self.client is not None:
            self._show_toast("Only the host can pause or start the round.", 2.5)
            return
        self.game.toggle_pause()
        self._last_tick_time = time.perf_counter()
        self.broadcast()
        self._sfx.play("click")

    # ------------------------------------------------------------------
    # Visual Juice Triggers (particles, score popups, shake, sound)
    # ------------------------------------------------------------------
    def _cell_center(self, cell: Position) -> Tuple[float, float]:
        bx, by = self._board_rect.left, self._board_rect.top
        return (
            bx + (cell[0] + 0.5) * self.CELL,
            by + (cell[1] + 0.5) * self.CELL,
        )

    def _spawn_burst(self, cx: float, cy: float, color: Tuple[int, int, int], count: int = 16, speed: float = 175.0):
        for _ in range(count):
            ang = random.uniform(0, math.tau)
            spd = random.uniform(speed * 0.35, speed)
            life = random.uniform(0.28, 0.58)
            rad = random.uniform(2.6, 5.6)
            self._particles.append(_Particle(
                cx, cy, math.cos(ang) * spd, math.sin(ang) * spd, life, rad, color
            ))

    def _trigger_feedback(self, prev_scores, prev_food, prev_bodies, prev_state):
        if self.game is None:
            return
        for i, score in enumerate(self.game.scores):
            old = prev_scores[i] if i < len(prev_scores) else 0
            if score > old:
                diff = score - old
                if prev_food is not None:
                    fx, fy = self._cell_center(prev_food)
                elif self.game.snakes[i].get_body():
                    fx, fy = self._cell_center(self.game.snakes[i].get_body()[0])
                else:
                    fx, fy = self._board_rect.center
                head_col = self._hex_to_rgb(self.PALETTES[i % len(self.PALETTES)][0])
                self._spawn_burst(fx, fy, self._C_FOOD, count=14, speed=180.0)
                self._spawn_burst(fx, fy, head_col, count=8, speed=130.0)
                self._floats.append(_FloatingText(fx, fy - 10, f"+{diff}", self._C_FOOD_CORE))
                self._sfx.play("eat")

        now_alive = list(getattr(self.game, "alive", [True] * len(self.game.snakes)))
        if len(self._prev_alive) == len(now_alive):
            for i, ok in enumerate(now_alive):
                if self._prev_alive[i] and not ok and i < len(prev_bodies) and prev_bodies[i]:
                    hx, hy = self._cell_center(prev_bodies[i][0])
                    col = self._hex_to_rgb(self.PALETTES[i % len(self.PALETTES)][1])
                    self._spawn_burst(hx, hy, col, count=24, speed=210.0)
                    self._shake_until = time.perf_counter() + 0.24
                    self._shake_mag = 7.0
                    self._sfx.play("crash")

        if prev_state == "RUNNING" and self.game.state not in ("RUNNING", "PAUSED", "READY"):
            self._shake_until = time.perf_counter() + 0.26
            self._shake_mag = 8.0
            won = (
                self.game.state == "YOU WIN"
                or (self.you is not None and self.you < len(self.game.names)
                    and self.game.state == f"{self.game.names[self.you]} WINS")
            )
            self._sfx.play("win" if won else "crash")
            for i, body in enumerate(prev_bodies):
                if body:
                    hx, hy = self._cell_center(body[0])
                    col = self._hex_to_rgb(self.PALETTES[i % len(self.PALETTES)][0])
                    self._spawn_burst(hx, hy, col, count=14, speed=150.0)

        self._prev_scores = list(self.game.scores)
        self._prev_alive = now_alive
        self._prev_state = self.game.state

    def _step_simulation(self):
        if self.server is not None and self.sync_lobby():
            return
        if self.game is None:
            return
        prev_bodies = [list(s.get_body()) for s in self.game.snakes]
        prev_scores = list(self.game.scores)
        prev_food = self.game.map.get_food()
        prev_state = self.game.state
        self.game.step()
        self._prev_bodies = prev_bodies
        self._trigger_feedback(prev_scores, prev_food, prev_bodies, prev_state)
        self.broadcast()

    def _update_fx(self, dt: float):
        alive_p = []
        for p in self._particles:
            p.life -= dt
            if p.life > 0:
                p.x += p.vx * dt
                p.y += p.vy * dt
                p.vx *= 0.92
                p.vy *= 0.92
                alive_p.append(p)
        self._particles = alive_p

        alive_f = []
        for f in self._floats:
            f.life -= dt
            if f.life > 0:
                f.y -= 42.0 * dt
                alive_f.append(f)
        self._floats = alive_f

    # ------------------------------------------------------------------
    # Main Native-DPI 60 FPS Pygame Loop
    # ------------------------------------------------------------------
    def _init_fonts(self):
        pg = self._pg
        s = self._ui_scale
        self._f_brand = pg.font.SysFont("segoeui", max(18, int(26 * s)), bold=True)
        self._f_title = pg.font.SysFont("segoeui", max(22, int(30 * s)), bold=True)
        self._f_h2 = pg.font.SysFont("segoeui", max(11, int(14 * s)), bold=True)
        self._f_body = pg.font.SysFont("segoeui", max(13, int(16 * s)))
        self._f_body_b = pg.font.SysFont("segoeui", max(13, int(16 * s)), bold=True)
        self._f_small = pg.font.SysFont("segoeui", max(11, int(14 * s)))
        self._f_small_b = pg.font.SysFont("segoeui", max(11, int(14 * s)), bold=True)
        self._f_mono = pg.font.SysFont("consolas", max(12, int(15 * s)), bold=True)

    def _run_pygame(self):
        os.environ.setdefault("SDL_VIDEO_CENTERED", "1")
        import pygame
        import pygame.gfxdraw as gfxdraw

        self._pg = pygame
        self._gfx = gfxdraw
        pygame.init()
        pygame.display.set_caption("Snake | OOP Team Project")

        self._compute_layout()
        self._screen = pygame.display.set_mode((self._win_w, self._win_h))
        self._init_fonts()

        self._sfx = _SoundEngine()
        self._bg_surface = self._build_background_surface(self._win_w, self._win_h)
        self._board_surface = self._build_board_surface(self._board_rect.width, self._board_rect.height)
        self._food_glow_cache = self._build_food_glow_surface()
        self._click_targets: List[Tuple[pygame.Rect, callable]] = []

        self.setup_mode()
        clock = pygame.time.Clock()

        while self._running:
            dt = clock.tick(60) / 1000.0
            now = time.perf_counter()

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self._running = False
                elif event.type == pygame.KEYDOWN:
                    self._handle_keydown(event)
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    self._handle_click(event.pos)

            if self.client is not None and (now - self._last_net_poll) >= 0.02:
                self._last_net_poll = now
                self._poll_lan_client()

            if self.client is None and self._modal is None:
                step_sec = self.interval / 1000.0
                if (now - self._last_tick_time) >= step_sec:
                    self._last_tick_time = now
                    self._step_simulation()

            self._update_fx(dt)
            self._render(now)
            pygame.display.flip()

    def _build_background_surface(self, w: int, h: int):
        pg = self._pg
        surf = pg.Surface((w, h))
        for y in range(h):
            t = y / max(h - 1, 1)
            col = self._lerp_color(self._C_BG_TOP, self._C_BG_BOT, t)
            pg.draw.line(surf, col, (0, y), (w, y))
        return surf

    def _build_board_surface(self, bw: int, bh: int):
        pg = self._pg
        surf = pg.Surface((bw, bh))
        c = self.CELL
        for y in range(self.HEIGHT):
            for x in range(self.WIDTH):
                col = self._C_BOARD_A if (x + y) % 2 == 0 else self._C_BOARD_B
                pg.draw.rect(surf, col, (x * c, y * c, c, c))
        grid_col = (19, 30, 52)
        for x in range(1, self.WIDTH):
            pg.draw.line(surf, grid_col, (x * c, 0), (x * c, bh), 1)
        for y in range(1, self.HEIGHT):
            pg.draw.line(surf, grid_col, (0, y * c), (bw, y * c), 1)
        return surf

    def _build_food_glow_surface(self):
        """Pre-render a smooth radial gradient glow for crisp 60 FPS pulsing food."""
        pg = self._pg
        size = int(self.CELL * 2.2)
        surf = pg.Surface((size, size), pg.SRCALPHA)
        cx = cy = size // 2
        max_r = size // 2
        for r in range(max_r, 0, -1):
            t = 1.0 - (r / max_r)
            alpha = int(115 * (t ** 2.4))
            pg.draw.circle(surf, (255, 180, 84, alpha), (cx, cy), r)
        return surf

    # ------------------------------------------------------------------
    # Event Handling (Game + Modals)
    # ------------------------------------------------------------------
    def _handle_click(self, pos: Tuple[int, int]):
        for rect, callback in reversed(self._click_targets):
            if rect.collidepoint(pos):
                callback()
                return

    def _handle_keydown(self, event):
        pg = self._pg
        if self._modal == "join":
            if event.key == pg.K_ESCAPE:
                self._modal = None
                self.fall_back()
            elif event.key in (pg.K_RETURN, pg.K_KP_ENTER):
                self._submit_join()
            elif event.key == pg.K_BACKSPACE:
                self._join_text = self._join_text[:-1]
                self._join_error = ""
            elif event.unicode and event.unicode.isprintable() and len(self._join_text) < 42:
                self._join_text += event.unicode
                self._join_error = ""
            return

        if self._modal == "controls":
            if self._ctrl_capture is not None:
                if event.key == pg.K_ESCAPE:
                    self._ctrl_capture = None
                    self._ctrl_notice = "Cancelled capture."
                    return
                key_name = self._pygame_key_to_name(event.key)
                if not key_name or key_name in ("space", "r", "escape"):
                    self._ctrl_notice = "That key is reserved. Try another key."
                    return
                player, direction = self._ctrl_capture
                self._assign_pending_key(player, direction, key_name)
                return
            if event.key == pg.K_ESCAPE:
                self._modal = None
            return

        key = self._pygame_key_to_name(event.key)
        if not key:
            return
        if key == "escape":
            self._running = False
            return
        if key == "r":
            self._sfx.play("click")
            self.restart()
            return
        if key == "space":
            self.pause()
            return
        if self.client is not None:
            direction = self.client_keys.direction_for(key)
            if direction is not None:
                self._record_input_feedback(direction, "key")
                self.client.send_direction(direction)
            return
        if self.game is not None and self.game.state in ("READY", "RUNNING"):
            for handler in self.keyboards:
                if handler.handles(key):
                    handler.feed_key(key)
                    d = handler.direction_for(key)
                    if d:
                        self._record_input_feedback(d, "key")
                    if self.game.state == "READY":
                        self.game.start()
                        self._last_tick_time = time.perf_counter()
                    return

    def _open_controls_modal(self):
        if self.client is None and self.game is not None and self.game.state == "RUNNING":
            self.game.toggle_pause()
        self._ctrl_pending = [dict(k) for k in self.bindings]
        self._ctrl_capture = None
        self._ctrl_notice = "Click any direction button, then press its new key."
        self._modal = "controls"
        self._sfx.play("click")

    def _assign_pending_key(self, player: int, direction: str, key_name: str):
        other = 1 - player
        if key_name in self._ctrl_pending[other]:
            self._ctrl_notice = f"'{key_name.upper()}' is already used by Player {other + 1}."
            return
        self._ctrl_pending[player] = {
            k: d for k, d in self._ctrl_pending[player].items()
            if d != direction and k != key_name
        }
        self._ctrl_pending[player][key_name] = direction
        self._ctrl_capture = None
        self._ctrl_notice = f"Assigned {key_name.upper()} to Player {player + 1} {direction}."
        self._sfx.play("click")

    def _apply_controls(self):
        if any(len(k) != 4 for k in self._ctrl_pending):
            self._ctrl_notice = "Every direction needs a distinct key before saving."
            return
        self.bindings = [dict(k) for k in self._ctrl_pending]
        if self.mode_value in ("Human vs AI", "Human vs Human"):
            for handler, keys in zip(self.keyboards, self.bindings):
                handler.key_map = dict(keys)
        self._modal = None
        self._sfx.play("click")
        self._show_toast("Controls updated!", 2.2)

    # ------------------------------------------------------------------
    # Rendering Pipeline (Native-DPI 60 FPS)
    # ------------------------------------------------------------------
    def _render(self, now: float):
        pg = self._pg
        scr = self._screen
        self._click_targets = []
        mouse = pg.mouse.get_pos()

        scr.blit(self._bg_surface, (0, 0))

        ox = oy = 0
        if now < self._shake_until:
            frac = (self._shake_until - now) / 0.25
            mag = self._shake_mag * frac
            ox = int(random.uniform(-mag, mag))
            oy = int(random.uniform(-mag, mag))

        self._draw_top_bar(scr, mouse)
        self._draw_board(scr, now, ox, oy, mouse)
        self._draw_sidebar(scr, now, mouse)

        if self._modal == "join":
            self._draw_join_modal(scr, now, mouse)
        elif self._modal == "controls":
            self._draw_controls_modal(scr, mouse)

        if self._toast_text and now < self._toast_until:
            self._draw_toast(scr, self._toast_text)

    def _draw_button(self, scr, rect, label, mouse, active=False, primary=False,
                     danger=False, font=None, callback=None, radius=9):
        pg = self._pg
        hovered = rect.collidepoint(mouse)
        if primary:
            bg = self._C_ACCENT_HI if hovered else self._C_ACCENT
            border = (110, 231, 183)
            fg = (6, 20, 14)
        elif danger:
            bg = (225, 29, 72) if hovered else (136, 19, 55)
            border = (244, 63, 94)
            fg = self._C_TEXT
        elif active:
            bg = (24, 54, 78) if not hovered else (30, 68, 96)
            border = self._C_ACCENT
            fg = self._C_ACCENT_HI
        else:
            bg = (32, 46, 76) if hovered else self._C_PANEL_ALT
            border = self._C_BORDER_HI if hovered else self._C_BORDER
            fg = self._C_TEXT

        pg.draw.rect(scr, bg, rect, border_radius=radius)
        pg.draw.rect(scr, border, rect, width=1, border_radius=radius)
        fnt = font or self._f_small_b
        txt = fnt.render(label, True, fg)
        scr.blit(txt, txt.get_rect(center=rect.center))
        if callback is not None:
            self._click_targets.append((rect, callback))

    def _draw_top_bar(self, scr, mouse):
        pg = self._pg
        bar = pg.Rect(0, 0, self._win_w, self._TOP_H)
        pg.draw.rect(scr, (11, 18, 32), bar)
        pg.draw.line(scr, self._C_BORDER, (0, self._TOP_H - 1), (self._win_w, self._TOP_H - 1), 1)

        self._aa_circle(scr, self._C_ACCENT, self._PAD + 9, self._TOP_H // 2, 7)
        brand = self._f_brand.render("SNAKE", True, self._C_TEXT)
        scr.blit(brand, (self._PAD + 26, (self._TOP_H - brand.get_height()) // 2 - 1))

        badge_x = self._PAD + 26 + brand.get_width() + 14
        badge_rect = pg.Rect(badge_x, (self._TOP_H - 26) // 2, 82, 26)
        pg.draw.rect(scr, (18, 46, 42), badge_rect, border_radius=13)
        pg.draw.rect(scr, self._C_ACCENT, badge_rect, width=1, border_radius=13)
        btxt = self._f_small_b.render("ARCADE", True, self._C_ACCENT_HI)
        scr.blit(btxt, btxt.get_rect(center=badge_rect.center))

        status_str = ""
        if self.game is not None:
            status_str = self.game.message or f"{self.mode_value}  \u2022  {self.difficulty_value}"
        stxt = self._f_body.render(status_str[:76], True, self._C_MUTED)
        scr.blit(stxt, (badge_rect.right + 20, (self._TOP_H - stxt.get_height()) // 2))

        sfx_label = "SFX: ON" if (self._sfx.available and self._sfx.enabled) else "SFX: OFF"
        sfx_w = 104
        sfx_rect = pg.Rect(self._win_w - self._PAD - sfx_w, (self._TOP_H - 34) // 2, sfx_w, 34)

        def toggle_sfx():
            self._sfx.enabled = not self._sfx.enabled
            self._sfx.play("click")

        self._draw_button(
            scr, sfx_rect, sfx_label, mouse,
            active=(self._sfx.available and self._sfx.enabled),
            callback=toggle_sfx, radius=17,
        )

    def _draw_board(self, scr, now: float, ox: int, oy: int, mouse):
        pg = self._pg
        rect = self._board_rect.move(ox, oy)

        frame = rect.inflate(8, 8)
        pg.draw.rect(scr, (4, 7, 14), frame.move(0, 5), border_radius=16)
        pg.draw.rect(scr, self._C_BORDER_HI, frame, border_radius=14)
        scr.blit(self._board_surface, rect.topleft)

        if self.game is None:
            return

        c = self.CELL
        # 1. Crisp beveled obstacles
        for x, y in self.game.map.get_obstacles():
            r = pg.Rect(rect.left + x * c + 3, rect.top + y * c + 3, c - 6, c - 6)
            pg.draw.rect(scr, self._C_OBS_SH, r.move(1, 2), border_radius=7)
            pg.draw.rect(scr, self._C_OBS_BASE, r, border_radius=7)
            pg.draw.rect(scr, self._C_OBS_HI, r, width=1, border_radius=7)
            inner = r.inflate(-14, -14)
            if inner.width > 4:
                pg.draw.rect(scr, (58, 78, 116), inner, border_radius=3)

        # 2. Smooth radial-glow pulsing food orb
        food = self.game.map.get_food()
        if food is not None:
            fx = rect.left + (food[0] + 0.5) * c
            fy = rect.top + (food[1] + 0.5) * c
            pulse = 0.5 + 0.5 * math.sin(now * 5.2)
            scale = 0.88 + 0.22 * pulse
            gw = int(self._food_glow_cache.get_width() * scale)
            glow = pg.transform.smoothscale(self._food_glow_cache, (gw, gw))
            scr.blit(glow, glow.get_rect(center=(int(fx), int(fy))))
            core_r = int(c * (0.31 + 0.04 * pulse))
            self._aa_circle(scr, self._C_FOOD, int(fx), int(fy), core_r)
            self._aa_circle(scr, self._C_FOOD_CORE, int(fx - 3), int(fy - 3), max(2, core_r // 2))

        # 3. 60 FPS Smooth Anti-Aliased Snakes
        alpha = 1.0
        if self.game.state == "RUNNING":
            step_sec = max(self.interval / 1000.0, 0.05)
            alpha = max(0.0, min(1.0, (now - self._last_tick_time) / step_sec))

        alive = getattr(self.game, "alive", None)
        for idx, snake in enumerate(self.game.snakes):
            if alive is not None and not alive[idx]:
                continue
            body = snake.get_body()
            if not body:
                continue
            prev = self._prev_bodies[idx] if idx < len(self._prev_bodies) else body
            self._draw_smooth_snake(scr, rect, idx, body, prev, alpha, food)

        # 4. Particles & Floating Score Popups
        for p in self._particles:
            ratio = p.life / p.max_life
            r = max(1, int(p.radius * ratio))
            col = self._lerp_color(self._C_BOARD_A, p.color, ratio)
            self._aa_circle(scr, col, int(p.x + ox), int(p.y + oy), r)

        for fl in self._floats:
            ratio = fl.life / fl.max_life
            surf = self._f_body_b.render(fl.text, True, fl.color)
            surf.set_alpha(int(255 * ratio))
            scr.blit(surf, surf.get_rect(center=(int(fl.x + ox), int(fl.y + oy))))

        # 5. Board State Overlay
        if self.game.state != "RUNNING" and self._modal is None:
            self._draw_board_overlay(scr, rect, now, mouse)

    def _interpolated_points(self, rect, body: List[Position], prev: List[Position], alpha: float):
        c = self.CELL
        can_interp = (
            len(prev) >= 1
            and abs(body[0][0] - prev[0][0]) + abs(body[0][1] - prev[0][1]) == 1
        )
        pts = []
        if not can_interp:
            for x, y in body:
                pts.append((rect.left + (x + 0.5) * c, rect.top + (y + 0.5) * c))
            return pts

        hx = prev[0][0] + (body[0][0] - prev[0][0]) * alpha
        hy = prev[0][1] + (body[0][1] - prev[0][1]) * alpha
        pts.append((rect.left + (hx + 0.5) * c, rect.top + (hy + 0.5) * c))

        for x, y in body[1:]:
            pts.append((rect.left + (x + 0.5) * c, rect.top + (y + 0.5) * c))

        if len(prev) == len(body) and abs(body[-1][0] - prev[-1][0]) + abs(body[-1][1] - prev[-1][1]) == 1:
            tx = prev[-1][0] + (body[-1][0] - prev[-1][0]) * alpha
            ty = prev[-1][1] + (body[-1][1] - prev[-1][1]) * alpha
            pts.append((rect.left + (tx + 0.5) * c, rect.top + (ty + 0.5) * c))

        return pts

    def _draw_capsule(self, surf, color, p1, p2, radius: int):
        """Draw a smooth anti-aliased capsule segment between two points."""
        pg = self._pg
        x1, y1 = p1
        x2, y2 = p2
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        if dist >= 0.5:
            nx, ny = -dy / dist * radius, dx / dist * radius
            poly = [
                (int(x1 + nx), int(y1 + ny)),
                (int(x2 + nx), int(y2 + ny)),
                (int(x2 - nx), int(y2 - ny)),
                (int(x1 - nx), int(y1 - ny)),
            ]
            self._gfx.filled_polygon(surf, poly, color)
            self._gfx.aapolygon(surf, poly, color)
        self._aa_circle(surf, color, int(x1), int(y1), radius)
        self._aa_circle(surf, color, int(x2), int(y2), radius)

    def _draw_smooth_snake(self, scr, rect, player_idx: int, body, prev, alpha: float, food):
        c = self.CELL
        pts = self._interpolated_points(rect, body, prev, alpha)
        if not pts:
            return

        head_col = self._hex_to_rgb(self.PALETTES[player_idx % len(self.PALETTES)][0])
        body_col = self._hex_to_rgb(self.PALETTES[player_idx % len(self.PALETTES)][1])
        tail_col = self._TAIL_COLORS[player_idx % len(self._TAIL_COLORS)]
        n = len(pts)
        base_r = c * 0.42

        # Soft drop shadow
        for i in range(n - 1, 0, -1):
            t = i / max(n - 1, 1)
            rad = max(6, int(base_r * (1.0 - 0.28 * t)))
            self._draw_capsule(
                scr, (5, 9, 18),
                (pts[i][0], pts[i][1] + 4),
                (pts[i - 1][0], pts[i - 1][1] + 4),
                rad,
            )

        # Anti-aliased tapered capsules (tail -> head)
        for i in range(n - 1, 0, -1):
            t = i / max(n - 1, 1)
            seg_col = self._lerp_color(body_col, tail_col, t)
            rad = max(6, int(base_r * (1.0 - 0.28 * t)))
            self._draw_capsule(scr, seg_col, pts[i], pts[i - 1], rad)

        # Head + highlight ring
        hx, hy = int(pts[0][0]), int(pts[0][1])
        head_r = int(base_r * 1.07)
        if player_idx == self.you and self.mode_value.startswith("LAN"):
            self._aa_circle(scr, (255, 255, 255), hx, hy, head_r + 3)
        self._aa_circle(scr, head_col, hx, hy, head_r)

        # Directional eyes
        if len(pts) >= 2:
            dx = pts[0][0] - pts[1][0]
            dy = pts[0][1] - pts[1][1]
            mag = math.hypot(dx, dy) or 1.0
            ux, uy = dx / mag, dy / mag
        else:
            ux, uy = 1.0, 0.0
        px, py = -uy, ux

        eye_fwd = head_r * 0.28
        eye_sep = head_r * 0.44
        look_x, look_y = ux, uy
        if food is not None:
            fx = rect.left + (food[0] + 0.5) * c
            fy = rect.top + (food[1] + 0.5) * c
            fdx, fdy = fx - hx, fy - hy
            fdist = math.hypot(fdx, fdy)
            if 1.0 < fdist < c * 6:
                look_x, look_y = fdx / fdist, fdy / fdist

        eye_r = max(4, int(head_r * 0.34))
        pupil_r = max(2, int(eye_r * 0.52))
        for side in (-1, 1):
            ex = hx + ux * eye_fwd + px * eye_sep * side
            ey = hy + uy * eye_fwd + py * eye_sep * side
            self._aa_circle(scr, (250, 252, 255), int(ex), int(ey), eye_r)
            self._aa_circle(scr, (11, 18, 33), int(ex + look_x * 1.8), int(ey + look_y * 1.8), pupil_r)

    def _draw_board_overlay(self, scr, rect, now: float, mouse):
        pg = self._pg
        dim = pg.Surface((rect.width, rect.height), pg.SRCALPHA)
        dim.fill((6, 10, 20, 152))
        scr.blit(dim, rect.topleft)

        card_w, card_h = min(rect.width - 40, 500), 235
        card = pg.Rect(0, 0, card_w, card_h)
        card.center = rect.center
        pg.draw.rect(scr, (15, 23, 40), card, border_radius=18)

        state = self.game.state
        is_end = state not in ("READY", "PAUSED", "CONNECTING")
        accent = self._C_ACCENT if not is_end else (
            self._C_FOOD if state == "DRAW" else self._C_ACCENT_HI
        )
        pg.draw.rect(scr, accent, card, width=2, border_radius=18)

        title = self._f_title.render(state, True, self._C_TEXT)
        scr.blit(title, title.get_rect(centerx=card.centerx, top=card.top + 28))

        sub = self.game.message or "Ready to play"
        if len(sub) > 64:
            sub = sub[:61] + "..."
        stxt = self._f_small.render(sub, True, self._C_MUTED)
        scr.blit(stxt, stxt.get_rect(centerx=card.centerx, top=card.top + 74))

        if state == "READY" and self.hand_handler is not None:
            tip = self._f_small.render("Move your index fingertip outside the camera box to steer", True, self._C_ACCENT_HI)
            scr.blit(tip, tip.get_rect(centerx=card.centerx, top=card.top + 104))
        elif is_end:
            score_summary = "   |   ".join(
                f"{n}: {s}" for n, s in zip(self.game.names, self.game.scores)
            )
            sc_surf = self._f_body_b.render(score_summary, True, self._C_FOOD_CORE)
            scr.blit(sc_surf, sc_surf.get_rect(centerx=card.centerx, top=card.top + 106))

        if self.client is None:
            btn = pg.Rect(card.centerx - 122, card.bottom - 70, 244, 46)
            if state in ("READY", "PAUSED"):
                lbl = "START ROUND  (SPACE)" if state == "READY" else "RESUME  (SPACE)"
                self._draw_button(scr, btn, lbl, mouse, primary=True, font=self._f_body_b, callback=self.pause, radius=11)
            else:
                self._draw_button(scr, btn, "PLAY AGAIN  (R)", mouse, primary=True, font=self._f_body_b, callback=self.restart, radius=11)

    # ------------------------------------------------------------------
    # Embedded Rounded Camera Feed + Modern Sidebar
    # ------------------------------------------------------------------
    def _blit_rounded_surface(self, dst, src, rect, radius=10):
        pg = self._pg
        w, h = rect.width, rect.height
        if self._cam_mask_size != (w, h):
            mask = pg.Surface((w, h), pg.SRCALPHA)
            pg.draw.rect(mask, (255, 255, 255, 255), (0, 0, w, h), border_radius=radius)
            self._cam_mask = mask
            self._cam_mask_size = (w, h)
        scaled = pg.transform.smoothscale(src, (w, h)).convert_alpha()
        scaled.blit(self._cam_mask, (0, 0), special_flags=pg.BLEND_RGBA_MULT)
        dst.blit(scaled, rect.topleft)

    def _draw_camera_card(self, scr, sx: int, y: int, sw: int, cam_h: int, now: float):
        pg = self._pg
        card = pg.Rect(sx, y, sw, cam_h)
        pg.draw.rect(scr, self._C_PANEL, card, border_radius=14)
        pg.draw.rect(scr, self._C_BORDER, card, width=1, border_radius=14)

        cam_on = self.hand_handler is not None
        header_y = y + 10
        scr.blit(self._f_h2.render("HAND TRACKING CAMERA", True, self._C_MUTED), (sx + 14, header_y))

        # Status / live direction pill on header right
        live_dir = getattr(self.hand_handler, "live_direction", None) if cam_on else None
        if live_dir:
            pill_txt, pill_bg, pill_fg = f"DIR: {live_dir}", (16, 68, 52), self._C_ACCENT_HI
        elif cam_on:
            status = getattr(self.hand_handler, "camera_status", "Live")
            pill_txt = status.upper()
            pill_bg = (18, 52, 46) if status == "Live" else (50, 42, 22)
            pill_fg = self._C_ACCENT_HI if status == "Live" else self._C_FOOD
        else:
            pill_txt, pill_bg, pill_fg = "OFF (2P MODE)", self._C_PANEL_ALT, self._C_MUTED

        pt = self._f_small_b.render(pill_txt, True, pill_fg)
        pr = pg.Rect(sx + sw - 14 - pt.get_width() - 18, header_y - 2, pt.get_width() + 18, 22)
        pg.draw.rect(scr, pill_bg, pr, border_radius=11)
        scr.blit(pt, pt.get_rect(center=pr.center))

        # Camera viewport inside the card
        vp = pg.Rect(sx + 14, y + 36, sw - 28, cam_h - 48)
        pg.draw.rect(scr, (9, 14, 26), vp, border_radius=10)

        frame_rgb = self.hand_handler.get_latest_frame() if cam_on and hasattr(self.hand_handler, "get_latest_frame") else None
        if frame_rgb is not None:
            fh, fw = frame_rgb.shape[:2]
            cam_surf = pg.image.frombuffer(frame_rgb.tobytes(), (fw, fh), "RGB")
            self._blit_rounded_surface(scr, cam_surf, vp, radius=10)
            pg.draw.rect(scr, self._C_ACCENT if live_dir else self._C_BORDER_HI, vp, width=1, border_radius=10)
        else:
            pg.draw.rect(scr, self._C_BORDER, vp, width=1, border_radius=10)
            if not cam_on:
                l1 = self._f_body_b.render("Local 2-Player Mode", True, self._C_TEXT)
                l2 = self._f_small.render("P1: WASD  \u2022  P2: Arrow Keys", True, self._C_MUTED)
            else:
                st = getattr(self.hand_handler, "camera_status", "Starting camera...")
                l1 = self._f_body_b.render(st, True, self._C_TEXT)
                l2 = self._f_small.render("Keyboard controls remain active", True, self._C_MUTED)
            scr.blit(l1, l1.get_rect(centerx=vp.centerx, centery=vp.centery - 12))
            scr.blit(l2, l2.get_rect(centerx=vp.centerx, centery=vp.centery + 14))

        return card.bottom

    def _draw_sidebar(self, scr, now: float, mouse):
        pg = self._pg
        sx = self._sidebar_x
        sw = self._SIDEBAR_W
        y = self._board_rect.top
        board_bot = self._board_rect.bottom
        total_h = self._board_rect.height
        gap = 12

        # Proportional vertical layout that always matches board height cleanly
        cam_h = int(total_h * 0.35)
        mode_h = int(total_h * 0.24)
        act_h = 92 if self._ui_scale >= 0.9 else 80
        score_h = total_h - cam_h - mode_h - act_h - gap * 3

        # --- Card 1: Embedded Live Webcam ---
        y = self._draw_camera_card(scr, sx, y, sw, cam_h, now) + gap

        # --- Card 2: Mode + Difficulty Combined Card ---
        c2 = pg.Rect(sx, y, sw, mode_h)
        pg.draw.rect(scr, self._C_PANEL, c2, border_radius=14)
        pg.draw.rect(scr, self._C_BORDER, c2, width=1, border_radius=14)
        scr.blit(self._f_h2.render("MODE & DIFFICULTY", True, self._C_MUTED), (sx + 14, y + 10))
        obs_cnt, ms = self.LEVELS[self.difficulty_value]
        info = self._f_small.render(f"{obs_cnt} obs \u2022 {ms}ms", True, self._C_ACCENT_HI)
        scr.blit(info, (sx + sw - 14 - info.get_width(), y + 10))

        btn_h = max(26, (mode_h - 58) // 3)
        bw = (sw - 36) // 2
        for idx, m in enumerate(self.MODES):
            row, col = divmod(idx, 2)
            r = pg.Rect(sx + 14 + col * (bw + 8), y + 34 + row * (btn_h + 6), bw, btn_h)
            self._draw_button(
                scr, r, m, mouse, active=(self.mode_value == m),
                callback=(lambda mode=m: (self._sfx.play("click"), self.setup_mode(mode))),
                radius=8,
            )

        diff_y = y + 34 + 2 * (btn_h + 6) + 2
        dw = (sw - 44) // 3
        for idx, lvl in enumerate(self.LEVELS):
            r = pg.Rect(sx + 14 + idx * (dw + 8), diff_y, dw, btn_h)

            def pick_lvl(level=lvl):
                if self.client is not None:
                    self._show_toast("Only the host chooses difficulty.", 2.2)
                    return
                self.difficulty_value = level
                self._sfx.play("click")
                self.restart()

            self._draw_button(scr, r, lvl, mouse, active=(self.difficulty_value == lvl), callback=pick_lvl, radius=8)
        y = c2.bottom + gap

        # --- Card 3: Live Scoreboard (+ LAN Host IP) ---
        c3 = pg.Rect(sx, y, sw, max(96, score_h))
        pg.draw.rect(scr, self._C_PANEL, c3, border_radius=14)
        pg.draw.rect(scr, self._C_BORDER, c3, width=1, border_radius=14)
        scr.blit(self._f_h2.render("SCOREBOARD", True, self._C_MUTED), (sx + 14, y + 10))

        if self.server is not None:
            ip_txt = self._f_mono.render(f"{local_ip()}:{self.server.port}", True, self._C_ACCENT_HI)
            scr.blit(ip_txt, (sx + sw - 14 - ip_txt.get_width(), y + 10))

        row_y = y + 36
        if self.game is not None:
            alive = getattr(self.game, "alive", [True] * len(self.game.names))
            row_h = min(32, max(24, (c3.height - 46) // max(len(self.game.names), 2) - 4))
            for i, (name, score) in enumerate(zip(self.game.names, self.game.scores)):
                pr = pg.Rect(sx + 14, row_y, sw - 28, row_h)
                pg.draw.rect(scr, self._C_PANEL_ALT, pr, border_radius=8)
                pcol = self._hex_to_rgb(self.PALETTES[i % len(self.PALETTES)][1])
                self._aa_circle(scr, pcol, pr.left + 14, pr.centery, 6)
                tag = " (YOU)" if (i == self.you) else ""
                if i < len(alive) and not alive[i]:
                    tag = " (OUT)"
                ntxt = self._f_small_b.render(
                    f"{name}{tag}", True,
                    self._C_TEXT if (i >= len(alive) or alive[i]) else self._C_MUTED,
                )
                scr.blit(ntxt, (pr.left + 28, pr.centery - ntxt.get_height() // 2))
                stxt = self._f_body_b.render(str(score), True, self._C_FOOD_CORE if score > 0 else self._C_MUTED)
                scr.blit(stxt, (pr.right - 12 - stxt.get_width(), pr.centery - stxt.get_height() // 2))
                row_y += row_h + 6
        y = c3.bottom + gap

        # --- Card 4: Action Buttons ---
        c4 = pg.Rect(sx, y, sw, max(78, board_bot - y))
        pg.draw.rect(scr, self._C_PANEL, c4, border_radius=14)
        pg.draw.rect(scr, self._C_BORDER, c4, width=1, border_radius=14)

        ab_h = max(28, (c4.height - 28) // 2)
        half_w = (sw - 36) // 2
        y1 = c4.top + 10
        y2 = y1 + ab_h + 8
        play_lbl = "Pause (Space)" if (self.game and self.game.state == "RUNNING") else "Start (Space)"
        self._draw_button(scr, pg.Rect(sx + 14, y1, half_w, ab_h), play_lbl, mouse, primary=True, callback=self.pause)
        self._draw_button(scr, pg.Rect(sx + 22 + half_w, y1, half_w, ab_h), "Restart (R)", mouse, callback=lambda: (self._sfx.play("click"), self.restart()))
        self._draw_button(scr, pg.Rect(sx + 14, y2, half_w, ab_h), "Controls", mouse, callback=self._open_controls_modal)
        self._draw_button(scr, pg.Rect(sx + 22 + half_w, y2, half_w, ab_h), "Quit (Esc)", mouse, danger=True, callback=lambda: setattr(self, "_running", False))

    # ------------------------------------------------------------------
    # In-Game Modals (LAN Join + Controls Remapping + Toast)
    # ------------------------------------------------------------------
    def _draw_join_modal(self, scr, now: float, mouse):
        pg = self._pg
        dim = pg.Surface((self._win_w, self._win_h), pg.SRCALPHA)
        dim.fill((4, 8, 16, 195))
        scr.blit(dim, (0, 0))

        card = pg.Rect(0, 0, 500, 260)
        card.center = (self._win_w // 2, self._win_h // 2)
        pg.draw.rect(scr, self._C_PANEL, card, border_radius=16)
        pg.draw.rect(scr, self._C_ACCENT, card, width=2, border_radius=16)

        scr.blit(self._f_title.render("Join LAN Game", True, self._C_TEXT), (card.left + 28, card.top + 22))
        scr.blit(self._f_small.render(f"Enter host IP address (default port {DEFAULT_PORT}, or ip:port):", True, self._C_MUTED), (card.left + 28, card.top + 64))

        inp = pg.Rect(card.left + 28, card.top + 96, card.width - 56, 44)
        pg.draw.rect(scr, (9, 14, 26), inp, border_radius=9)
        pg.draw.rect(scr, self._C_ACCENT_HI, inp, width=2, border_radius=9)
        caret = "|" if int(now * 2) % 2 == 0 else ""
        itxt = self._f_mono.render(self._join_text + caret, True, self._C_TEXT)
        scr.blit(itxt, (inp.left + 14, inp.centery - itxt.get_height() // 2))

        if self._join_error:
            err = self._f_small.render(self._join_error[:62], True, self._C_DANGER)
            scr.blit(err, (card.left + 28, card.top + 150))

        self._draw_button(scr, pg.Rect(card.right - 144, card.bottom - 62, 116, 40), "Connect", mouse, primary=True, callback=self._submit_join)
        self._draw_button(scr, pg.Rect(card.right - 270, card.bottom - 62, 116, 40), "Cancel", mouse, callback=lambda: (setattr(self, "_modal", None), self.fall_back()))

    def _draw_controls_modal(self, scr, mouse):
        pg = self._pg
        dim = pg.Surface((self._win_w, self._win_h), pg.SRCALPHA)
        dim.fill((4, 8, 16, 195))
        scr.blit(dim, (0, 0))

        card = pg.Rect(0, 0, 560, 390)
        card.center = (self._win_w // 2, self._win_h // 2)
        pg.draw.rect(scr, self._C_PANEL, card, border_radius=16)
        pg.draw.rect(scr, self._C_BORDER_HI, card, width=2, border_radius=16)

        scr.blit(self._f_title.render("Player Controls", True, self._C_TEXT), (card.left + 28, card.top + 20))
        scr.blit(self._f_small.render(self._ctrl_notice[:72], True, self._C_ACCENT_HI), (card.left + 28, card.top + 62))

        for p_idx in (0, 1):
            col_x = card.left + 28 + p_idx * 260
            col_title = self._f_body_b.render(f"Player {p_idx + 1}", True, self._hex_to_rgb(self.PALETTES[p_idx][0]))
            scr.blit(col_title, (col_x, card.top + 96))
            inv = {d: k for k, d in self._ctrl_pending[p_idx].items()}
            for r_idx, d in enumerate(("UP", "DOWN", "LEFT", "RIGHT")):
                ry = card.top + 130 + r_idx * 46
                scr.blit(self._f_small_b.render(d, True, self._C_MUTED), (col_x, ry + 10))
                waiting = (self._ctrl_capture == (p_idx, d))
                lbl = "Press key..." if waiting else inv.get(d, "-").upper()
                br = pg.Rect(col_x + 74, ry, 156, 36)
                self._draw_button(
                    scr, br, lbl, mouse, active=waiting,
                    callback=lambda p=p_idx, dr=d: (
                        setattr(self, "_ctrl_capture", (p, dr)),
                        setattr(self, "_ctrl_notice", f"Press a new key for Player {p + 1} {dr} (Esc cancels)."),
                    ),
                )

        def reset_defaults():
            self._ctrl_pending = [
                {"w": "UP", "s": "DOWN", "a": "LEFT", "d": "RIGHT"},
                {"up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT"},
            ]
            self._ctrl_capture = None
            self._ctrl_notice = "Restored defaults. Click Save to apply."
            self._sfx.play("click")

        self._draw_button(scr, pg.Rect(card.left + 28, card.bottom - 58, 148, 38), "Reset Defaults", mouse, callback=reset_defaults)
        self._draw_button(scr, pg.Rect(card.right - 240, card.bottom - 58, 100, 38), "Cancel", mouse, callback=lambda: setattr(self, "_modal", None))
        self._draw_button(scr, pg.Rect(card.right - 130, card.bottom - 58, 102, 38), "Save", mouse, primary=True, callback=self._apply_controls)

    def _draw_toast(self, scr, text: str):
        pg = self._pg
        surf = self._f_small_b.render(text[:78], True, self._C_TEXT)
        box = pg.Rect(0, 0, surf.get_width() + 36, 38)
        box.midbottom = (self._board_rect.centerx, self._board_rect.bottom - 16)
        pg.draw.rect(scr, (20, 32, 54), box, border_radius=19)
        pg.draw.rect(scr, self._C_ACCENT, box, width=1, border_radius=19)
        scr.blit(surf, surf.get_rect(center=box.center))
