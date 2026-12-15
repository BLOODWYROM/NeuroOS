import mss
import cv2
import numpy as np
import time


def run():

    frame_count = 0
    start_time = time.perf_counter()

    with mss.mss() as sct:

        monitor = sct.monitors[1]

        try:
            while True:

                screenshot = sct.grab(monitor)

                frame = np.array(screenshot)

                frame = cv2.cvtColor(
                    frame,
                    cv2.COLOR_BGRA2BGR
                )

                frame = cv2.resize(frame, (756, 491))

                frame_count += 1

                elapsed = time.perf_counter() - start_time

                fps = frame_count / elapsed

                cv2.putText(
                    frame,
                    f"FPS: {fps:.1f}",
                    (20, 35),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.8,
                    (0, 255, 0),
                    2
                )

                cv2.imshow("NeuroOS Live Vision", frame)

                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

        finally:
            cv2.destroyAllWindows()

    print("Total frames:", frame_count)
    print("Average FPS:", round(fps, 2))


if __name__ == "__main__":
    run()
