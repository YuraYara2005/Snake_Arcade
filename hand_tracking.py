
import cv2
import mediapipe as mp
import threading

class HandTrackingHandler:

    def __init__(self, camera_index=0, threshold=0.18):
        self.direction = None
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.camera_index = camera_index
        self.threshold = threshold

        self.thread = threading.Thread(
            target=self.detect_hand,
            daemon=True
        )
        self.thread.start()

    def get_direction(self):
        with self.lock:
            direction = self.direction
            self.direction = None
            return direction

    def detect_hand(self):

        cap = cv2.VideoCapture(self.camera_index)

        if not cap.isOpened():
            print("Error: Cannot open webcam.")
            return

        mp_hands = mp.solutions.hands
        mp_draw = mp.solutions.drawing_utils

        try:
            with mp_hands.Hands(
                max_num_hands=1,
                min_detection_confidence=0.7,
                min_tracking_confidence=0.7
            ) as hands:

                while not self.stop_event.is_set():

                    success, frame = cap.read()

                    if not success:
                        break

                    frame = cv2.flip(frame, 1)

                    rgb = cv2.cvtColor(
                        frame, cv2.COLOR_BGR2RGB
                    )
                    h, w, _ = frame.shape

                    results = hands.process(rgb)

                    if results.multi_hand_landmarks:

                        hand = results.multi_hand_landmarks[0]

                        mp_draw.draw_landmarks(
                            frame,
                            hand,
                            mp_hands.HAND_CONNECTIONS
                        )

                        # Index fingertip
                        x = hand.landmark[8].x
                        y = hand.landmark[8].y

                        dx = x - 0.5
                        dy = y - 0.5

                        direction = None

                        # Ignore the central area
                        if max(abs(dx), abs(dy)) > self.threshold:

                            if abs(dx) > abs(dy):
                                direction = (
                                    "RIGHT" if dx > 0 else "LEFT"
                                )
                            else:
                                direction = (
                                    "DOWN" if dy > 0 else "UP"
                                )

                        if direction:
                            with self.lock:
                                self.direction = direction

                        px, py = int(x * w), int(y * h)

                        cv2.circle(
                            frame, (px, py), 10,
                            (0, 255, 0), -1
                        )

                    cv2.line(
                        frame, (w // 2, 0),
                        (w // 2, h), (255, 255, 255), 1
                    )

                    cv2.imshow("Snake Hand Controller", frame)

                    if cv2.waitKey(1) & 0xFF == 27:
                        self.stop_event.set()
                        break

        finally:
            cap.release()
            cv2.destroyAllWindows()

    def stop(self):
        self.stop_event.set()

        if self.thread.is_alive():
            self.thread.join(timeout=2)
