# Snake Arcade & Hand-Controlled Ping-Pong

A Python OOP & Computer Vision project featuring two webcam-interactive games:

1. **Snake Arcade (`main.py`)** — A 60 FPS multiplayer Snake game with a BFS/flood-fill AI opponent, embedded MediaPipe hand tracking, custom controls, and 4-player TCP LAN multiplayer.
2. **Hand-Controlled Ping-Pong (`Ping-Pong.py`)** — A 2-paddle webcam Pong game controlled by moving your left and right hands in front of the camera.

---

## Requirements

- **Python 3.10** *(recommended — `mediapipe==0.10.21` requires Python ≤ 3.12 and provides the `mp.solutions` API used by both games)*
- A webcam *(optional for Snake — keyboard fallback is built in; required for Ping-Pong)*

---

## Setup

Clone the repository and create a Python 3.10 virtual environment:

```powershell
git clone <your-repo-url>
cd snake_game

py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

> **Note for `cvzone` + `mediapipe`:** If `pip` ever warns about `opencv-python` vs `opencv-contrib-python`, install `cvzone==1.6.1` with `--no-deps`:
> ```powershell
> pip install mediapipe==0.10.21 pygame-ce==2.5.8
> pip install --no-deps cvzone==1.6.1
> ```

---

## 1. Snake Arcade (`main.py`)

### Run
```powershell
python main.py
```

### Features
- **4 Game Modes:**
  - **Human vs AI** — Play with webcam hand tracking (keyboard backup) against an autonomous AI.
  - **Human vs Human** — Local 2-player duel on one keyboard (`WASD` vs `Arrow Keys`) with an in-game key remapper.
  - **LAN Host** — Host a TCP server on port `5555` for up to 4 players (last snake standing).
  - **LAN Join** — Connect to a host's `IP:port` and play in real time with synced board snapshots.
- **60 FPS Modern UI (`gui.py`):** Native-DPI Pygame-CE rendering, smoothly interpolated tapered snakes with directional eyes, glowing pulsing food, particle bursts, floating `+10` popups, procedural sound effects (`SFX: ON/OFF`), and an embedded 16:9 hand-tracking camera preview.
- **Difficulty Presets (28×20 Grid):**
  - **Easy:** 12 obstacles, 260 ms/tick
  - **Medium:** 30 obstacles, 150 ms/tick
  - **Hard:** 55 obstacles, 120 ms/tick
- **Smart AI (`aisnake.py`):** Shortest-path Breadth-First Search (BFS) to food with a flood-fill reachability fallback when trapped.
- **Hand Tracking Controls:** Move your **index fingertip** outside the center dead-zone box in the embedded camera preview (`UP`, `DOWN`, `LEFT`, `RIGHT`). Press **Space** or click **Start** to begin a round.

### Controls (Snake)
| Action | Key |
| --- | --- |
| Player 1 Move | `W` `A` `S` `D` *(or Hand Tracking)* |
| Player 2 Move *(Human vs Human)* | `Arrow Keys` |
| Start / Pause | `Space` |
| Restart Round | `R` |
| Quit | `Esc` |

### Automated Self-Tests
Run the 19 headless `unittest` regression tests (covering movement, delayed growth, vacating tail, AI routing, duel fairness, multiplayer elimination, and TCP LAN loopback):

```powershell
python main.py --self-test
```

---

## 2. Hand-Controlled Ping-Pong (`Ping-Pong.py`)

### Run
```powershell
python Ping-Pong.py
```

### How to Play
- Hold your **left hand** in the left half of the webcam frame to move the left pink paddle, and your **right hand** in the right half to move the right pink paddle.
- Every paddle hit speeds up the yellow ball (up to `MAX_SPEED = 35`).
- Uses sprite assets in the `Resources/` folder (`Background.png`, `Ball.png`, `bat1.png`, `bat2.png`, `gameOver.png`).

### Controls (Ping-Pong)
| Action | Key |
| --- | --- |
| Restart | `R` |
| Quit | `Q` or `Esc` |

---

## Project Structure

```text
snake_game/
├── main.py                              # Entry point & 19 headless unit tests (--self-test)
├── gui.py                               # 60 FPS native-DPI Pygame UI & embedded hand-tracking preview
├── game_controller.py                   # GameController, DuelGameController, MultiGameController
├── isnake.py                            # ISnake interface & BaseSnake movement/growth rules
├── human_snake.py                       # HumanSnake input delegation
├── aisnake.py                           # AISnake (BFS shortest path + flood-fill survival)
├── game_map.py                          # Map, Obstacle dataclass, IObstacleGenerator
├── food.py                              # Food spawning logic
├── handelers.py                         # IInputHandler interface & KeyboardHandler
├── hand_tracking.py                     # OpenCV + MediaPipe hand-tracking handler
├── network.py                           # Host-authoritative TCP LAN server/client (port 5555)
├── Ping-Pong.py                         # 2-hand webcam Ping-Pong game (cvzone + OpenCV)
├── Resources/                           # PNG sprites for Ping-Pong
├── Snake_OOP_Project_Presentation.pptx  # Project presentation slides
├── requirements.txt                     # Python dependencies
└── README.md                            # Project documentation
```
