"""LAN multiplayer for the Snake game.

Design (host-authoritative):

* One player *hosts*.  The host's window runs the real game
  (``MultiGameController``) and also plays as Player 1.
* Every other player *joins* with the host's IP address.  A client only sends
  its wanted direction; it never simulates anything.
* After every game tick the host broadcasts the whole board (snakes, food,
  obstacles, scores, state) and each client just draws what it receives.

Wire format: one JSON object per line over TCP ("newline-delimited JSON").

client -> host   {"type": "hello", "v": 1}          first message, required
                 {"type": "dir", "dir": "UP"}       a requested turn
host -> client   {"type": "welcome", "v": 1}
                 {"type": "full"}                    lobby full, then closes
                 {"type": "assign", "slot": 2}       your snake index (-1 = spectator)
                 {"type": "state", ...}              board snapshot, see snapshot()

Nothing here touches Tkinter; the GUI polls these objects from its own thread.
"""

import json
import queue
import socket
import threading

from handelers import IInputHandler
from isnake import DIRECTIONS

DEFAULT_PORT = 5555
PROTOCOL_VERSION = 1
MAX_PLAYERS = 4
MAX_LINE = 1 << 16          # refuse absurdly long lines from a misbehaving peer
HELLO_TIMEOUT = 5.0         # seconds a new connection has to say hello


def local_ip():
    """Best-guess LAN address of this machine (no traffic is actually sent)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        probe.close()


class NetworkInputHandler(IInputHandler):
    """Thread-safe 'latest requested direction' for a remote player."""

    def __init__(self):
        self._lock = threading.Lock()
        self._direction = None

    def push(self, direction):
        if direction in DIRECTIONS:
            with self._lock:
                self._direction = direction

    def clear(self):
        with self._lock:
            self._direction = None

    def get_direction(self):
        with self._lock:
            direction, self._direction = self._direction, None
            return direction


class Connection:
    """A TCP socket with its own reader and writer threads.

    ``send`` never blocks the caller: messages go through a small queue and, if
    a peer is too slow, the oldest queued message is dropped (snapshots are
    full states, so skipping one is harmless).
    """

    def __init__(self, sock, on_message, on_close):
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        sock.settimeout(None)
        self.sock = sock
        self._on_message, self._on_close = on_message, on_close
        self._out = queue.Queue(maxsize=16)
        self._closed = threading.Event()
        self._close_lock = threading.Lock()
        self.ready = False          # set by the owner after a valid hello
        threading.Thread(target=self._read_loop, daemon=True).start()
        threading.Thread(target=self._write_loop, daemon=True).start()

    @property
    def closed(self):
        return self._closed.is_set()

    def send(self, message):
        if self.closed:
            return
        data = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        while True:
            try:
                self._out.put_nowait(data)
                return
            except queue.Full:
                try:
                    self._out.get_nowait()
                except queue.Empty:
                    pass

    def close(self):
        with self._close_lock:
            if self._closed.is_set():
                return
            self._closed.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        try:
            self._out.put_nowait(None)
        except queue.Full:
            pass
        self._on_close(self)

    def _read_loop(self):
        try:
            with self.sock.makefile("rb") as stream:
                while not self.closed:
                    line = stream.readline(MAX_LINE + 1)
                    if not line or len(line) > MAX_LINE:
                        break
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(message, dict):
                        self._on_message(self, message)
        except (OSError, ValueError):
            pass
        finally:
            self.close()

    def _write_loop(self):
        try:
            while True:
                data = self._out.get()
                if data is None:
                    break
                self.sock.sendall(data)
        except OSError:
            pass
        finally:
            self.close()


class RemoteClient:
    """Host-side record of one connected player."""

    _next_id = 0

    def __init__(self, connection):
        RemoteClient._next_id += 1
        self.id = RemoteClient._next_id
        self.connection = connection
        self.input = NetworkInputHandler()
        self.slot = -1              # index of this player's snake, -1 = spectating

    @property
    def connected(self):
        return not self.connection.closed

    def send(self, message):
        self.connection.send(message)


class LanServer:
    """Accepts players for the host's game."""

    def __init__(self, port=DEFAULT_PORT, max_clients=MAX_PLAYERS - 1, bind="0.0.0.0"):
        self.max_clients = max_clients
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._sock.bind((bind, port))
            self._sock.listen(8)
        except OSError:
            self._sock.close()
            raise
        self.port = self._sock.getsockname()[1]
        self._lock = threading.Lock()
        self._clients = []
        self._stopped = threading.Event()
        # Set whenever somebody joins or leaves; the GUI polls and clears it.
        self.changed = threading.Event()

    def start(self):
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def clients(self):
        """Connected players in join order."""
        with self._lock:
            return [c for c in self._clients if c.connected]

    def broadcast(self, message):
        for client in self.clients():
            client.send(message)

    def stop(self):
        self._stopped.set()
        try:
            self._sock.close()
        except OSError:
            pass
        with self._lock:
            clients, self._clients = self._clients, []
        for client in clients:
            client.connection.close()

    # -- internals -----------------------------------------------------
    def _accept_loop(self):
        while not self._stopped.is_set():
            try:
                sock, _ = self._sock.accept()
            except OSError:
                break
            connection = Connection(sock, self._on_message, self._on_close)
            timer = threading.Timer(
                HELLO_TIMEOUT, lambda c=connection: None if c.ready else c.close())
            timer.daemon = True
            timer.start()

    def _on_message(self, connection, message):
        if not connection.ready:
            if message.get("type") != "hello" or message.get("v") != PROTOCOL_VERSION:
                connection.close()
                return
            with self._lock:
                if len([c for c in self._clients if c.connected]) >= self.max_clients:
                    full = True
                else:
                    full = False
                    client = RemoteClient(connection)
                    connection.client = client
                    connection.ready = True
                    self._clients.append(client)
            if full:
                connection.send({"type": "full"})
                # Give the writer thread a moment to flush before hanging up.
                threading.Timer(0.5, connection.close).start()
                return
            client.send({"type": "welcome", "v": PROTOCOL_VERSION})
            self.changed.set()
            return
        client = getattr(connection, "client", None)
        if client is not None and message.get("type") == "dir":
            client.input.push(message.get("dir"))

    def _on_close(self, connection):
        client = getattr(connection, "client", None)
        if client is None:
            return
        with self._lock:
            if client in self._clients:
                self._clients.remove(client)
        self.changed.set()


class LanClient:
    """Joiner side: connects to a host and collects its messages."""

    def __init__(self):
        self._inbox = queue.Queue()
        self.connection = None

    def connect(self, host, port=DEFAULT_PORT, timeout=4.0):
        sock = socket.create_connection((host, port), timeout=timeout)
        self.connection = Connection(sock, self._on_message, self._on_close)
        self.connection.send({"type": "hello", "v": PROTOCOL_VERSION})

    @property
    def connected(self):
        return self.connection is not None and not self.connection.closed

    def send_direction(self, direction):
        if self.connected and direction in DIRECTIONS:
            self.connection.send({"type": "dir", "dir": direction})

    def poll(self):
        """Return every message received since the last call."""
        messages = []
        while True:
            try:
                messages.append(self._inbox.get_nowait())
            except queue.Empty:
                return messages

    def close(self):
        if self.connection is not None:
            self.connection.close()

    def _on_message(self, connection, message):
        self._inbox.put(message)

    def _on_close(self, connection):
        self._inbox.put({"type": "closed"})


def snapshot(game):
    """Everything a client needs to draw the board (works for any controller)."""
    alive = list(getattr(game, "alive", [True] * len(game.snakes)))
    food = game.map.get_food()
    return {
        "type": "state",
        "w": game.map.width,
        "h": game.map.height,
        "food": list(food) if food is not None else None,
        "obstacles": [list(p) for p in game.map.get_obstacles()],
        "names": list(game.names),
        "scores": list(game.scores),
        "alive": alive,
        "bodies": [[list(p) for p in snake.get_body()] if alive[i] else []
                   for i, snake in enumerate(game.snakes)],
        "state": game.state,
        "message": game.message,
    }


class _RemoteMap:
    def __init__(self):
        self.width = self.height = 0
        self._food, self._obstacles = None, []

    def get_food(self):
        return self._food

    def get_obstacles(self):
        return list(self._obstacles)


class _RemoteSnake:
    def __init__(self, body):
        self._body = body

    def get_body(self):
        return list(self._body)


class RemoteGame:
    """Client-side stand-in for a game controller, filled from snapshots.

    It exposes the same attributes the GUI's draw() reads from a real
    controller (map, snakes, scores, names, state, message, alive).
    """

    def __init__(self):
        self.map = _RemoteMap()
        self.snakes, self.scores, self.alive = [], [], []
        self.names = ()
        self.state = "CONNECTING"
        self.message = "Connecting to the host..."
        self.you = -1

    def apply(self, snap):
        self.map.width, self.map.height = snap["w"], snap["h"]
        food = snap.get("food")
        self.map._food = tuple(food) if food else None
        self.map._obstacles = [tuple(p) for p in snap.get("obstacles", [])]
        self.names = tuple(snap["names"])
        self.scores = list(snap["scores"])
        self.alive = list(snap["alive"])
        self.snakes = [_RemoteSnake([tuple(p) for p in body]) for body in snap["bodies"]]
        self.state = snap["state"]
        self.message = str(snap.get("message", "")).replace(
            "Press R to restart.", "The host can press R to restart.")
