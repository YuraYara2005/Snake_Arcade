"""
Hand-Controlled Pong  --  Session 5: Computer Vision
====================================================
Your hands are the paddles. Move a hand up/down in front of the webcam
and the bat on that side of the screen follows it.

How it works (one loop, repeated ~30 times per second):
    camera frame -> flip -> HAND DETECTION (pretrained deep-learning model)
    -> move bats -> move ball -> check collisions -> draw -> show

Needs:  pip install opencv-python cvzone mediapipe numpy
Files:  a "Resources" folder next to this script containing
        Background.png, Ball.png, bat1.png, bat2.png, gameOver.png
Keys:   R = restart     Q or Esc = quit
"""
import os

import cv2
import cvzone
import numpy as np
from cvzone.HandTrackingModule import HandDetector

# ---------------------------------------------------------------------------
# 1. SETTINGS  (change these to experiment)
# ---------------------------------------------------------------------------
FRAME_W, FRAME_H = 1280, 720      # every frame is resized to this
HALF_W = FRAME_W // 2             # left half of the screen -> left bat

DETECTION_CONFIDENCE = 0.8        # confidence threshold for the hand detector
MAX_HANDS = 2

START_SPEED = 15                  # ball speed in pixels per frame
SPEED_STEP = 1                    # extra speed added on every bat hit
MAX_SPEED = 35                    # cap so the ball cannot skip past a bat

LEFT_BAT_X = 59
RIGHT_BAT_X = 1195
BAT_Y_MIN, BAT_Y_MAX = 20, 415    # keep the bat inside the play area

BALL_Y_MIN, BALL_Y_MAX = 10, 500  # top / bottom walls
OUT_LEFT, OUT_RIGHT = 40, 1200    # ball past these x values = game over

# ---------------------------------------------------------------------------
# 2. LOAD THE IMAGES
#    Images are NumPy arrays of shape (height, width, channels).
#    PNGs with transparency have 4 channels (B, G, R, Alpha), so we load
#    them with IMREAD_UNCHANGED to keep the Alpha channel.
# ---------------------------------------------------------------------------
BASE = os.path.dirname(os.path.abspath(__file__))


def load_image(name, flag=cv2.IMREAD_COLOR):
    path = os.path.join(BASE, "Resources", name)
    img = cv2.imread(path, flag)
    if img is None:
        raise FileNotFoundError(f"Could not read {path}")
    return img


imgBackground = load_image("Background.png")
imgGameOver = load_image("gameOver.png")
imgBall = load_image("Ball.png", cv2.IMREAD_UNCHANGED)
imgBat1 = load_image("bat1.png", cv2.IMREAD_UNCHANGED)
imgBat2 = load_image("bat2.png", cv2.IMREAD_UNCHANGED)

bat_h, bat_w, _ = imgBat1.shape   # height and width of a bat, in pixels

# ---------------------------------------------------------------------------
# 3. CAMERA AND HAND DETECTOR
#    HandDetector wraps a PRETRAINED neural network (MediaPipe Hands).
#    We never train it: we only run inference on every frame.
# ---------------------------------------------------------------------------
                     # Windows: DirectShow opens faster

cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)

cap.set(3, FRAME_W)                       # 3 = frame width
cap.set(4, FRAME_H)                       # 4 = frame height

detector = HandDetector(detectionCon=DETECTION_CONFIDENCE, maxHands=MAX_HANDS)

cv2.namedWindow("Image", cv2.WINDOW_NORMAL)


# ---------------------------------------------------------------------------
# 4. GAME STATE AND HELPERS
# ---------------------------------------------------------------------------
def new_game():
    """Return the starting state: ball position, speeds, game-over flag, score."""
    return [100, 100], START_SPEED, START_SPEED, False, [0, 0]


def speed_up(v):
    """Make a speed a bit faster (keeping its sign), up to MAX_SPEED."""
    v += SPEED_STEP if v > 0 else -SPEED_STEP
    return max(-MAX_SPEED, min(MAX_SPEED, v))


ballPos, speedX, speedY, gameOver, score = new_game()

# ---------------------------------------------------------------------------
# 5. THE MAIN LOOP  (one pass = one video frame)
# ---------------------------------------------------------------------------
while True:
    # 5.1 Read a frame from the camera
    success, img = cap.read()
    if not success:
        print("Could not read from the camera.")
        break
    
    img = cv2.resize(img, (FRAME_W, FRAME_H))   # make sure the size is what we expect
    img = cv2.flip(img, 1)                      # mirror view: moving right looks like right
    imgRaw = img.copy()                         # clean copy for the small preview

    # 5.2 Detect hands (deep-learning inference) and draw their landmarks
    hands, img = detector.findHands(img, flipType=False)

    # 5.3 Blend the game background over the camera image (20% camera, 80% game)
    img = cv2.addWeighted(img, 0.2, imgBackground, 0.8, 0)

    # 5.4 Bats follow the hands. A hand in the left half controls the left bat,
    #     a hand in the right half controls the right bat.
    for hand in hands:
        x, y, w, h = hand["bbox"]                 # bounding box of the hand
        cx = x + w // 2                           # horizontal centre of the box
        batY = int(np.clip(y - bat_h // 2, BAT_Y_MIN, BAT_Y_MAX))

        if cx < HALF_W:                           # ----- left bat -----
            img = cvzone.overlayPNG(img, imgBat1, (LEFT_BAT_X, batY))
            hit = (45 < ballPos[0] < LEFT_BAT_X + bat_w + 10
                   and batY < ballPos[1] < batY + bat_h
                   and speedX < 0)                # ball must be moving towards the bat
            if hit:
                speedX = speed_up(-speedX)        # bounce back, a little faster
                speedY = speed_up(speedY)
                ballPos[0] += 30                  # push the ball out of the bat
                score[0] += 1
        else:                                     # ----- right bat -----
            img = cvzone.overlayPNG(img, imgBat2, (RIGHT_BAT_X, batY))
            hit = (RIGHT_BAT_X - 50 < ballPos[0] < RIGHT_BAT_X
                   and batY < ballPos[1] < batY + bat_h
                   and speedX > 0)
            if hit:
                speedX = speed_up(-speedX)
                speedY = speed_up(speedY)
                ballPos[0] -= 30
                score[1] += 1

    # 5.5 Game over when the ball gets past a bat
    if ballPos[0] < OUT_LEFT or ballPos[0] > OUT_RIGHT:
        gameOver = True

    if gameOver:
        img = imgGameOver.copy()                  # copy: do not draw on the original
        cv2.putText(img, str(score[0] + score[1]).zfill(2), (585, 360),
                    cv2.FONT_HERSHEY_COMPLEX, 2.5, (200, 0, 200), 5)
    else:
        # 5.6 Move the ball; bounce off the top and bottom walls
        if ballPos[1] >= BALL_Y_MAX or ballPos[1] <= BALL_Y_MIN:
            speedY = -speedY
        ballPos[0] += speedX
        ballPos[1] += speedY

        # 5.7 Draw the ball and the two scores
        img = cvzone.overlayPNG(img,imgBall, ballPos)
        cv2.putText(img, str(score[0]), (300, 650), cv2.FONT_HERSHEY_COMPLEX,
                    3, (255, 255, 255), 5)
        cv2.putText(img, str(score[1]), (900, 650), cv2.FONT_HERSHEY_COMPLEX,
                    3, (255, 255, 255), 5)

    # 5.8 Small webcam preview in the bottom-left corner (array slicing!)
    img[580:700, 20:233] = cv2.resize(imgRaw, (213, 120))

    # 5.9 Show the frame and read the keyboard
    cv2.imshow("Image", img)
    key = cv2.waitKey(1)
    if key == ord("r"):
        ballPos, speedX, speedY, gameOver, score = new_game()
    elif key == ord("q") or key == 27:            # q or Esc
        break

cap.release()
cv2.destroyAllWindows()
