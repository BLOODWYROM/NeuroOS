import mss
import numpy as np
import cv2
from pathlib import Path


class ScreenCapture:

    def capture(self):
        with mss.mss() as sct:
            monitor = sct.monitors[1]
            screenshot = sct.grab(monitor)
            image = np.array(screenshot)
            image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
            return image

    def save(self, image):
        Path("screenshots").mkdir(exist_ok=True)
        path = "screenshots/screen.png"

        if not cv2.imwrite(path, image):
            raise IOError("Failed to save screenshot")

        return path


if __name__ == "__main__":
    engine = ScreenCapture()
    image = engine.capture()
    path = engine.save(image)

    print("Screenshot captured successfully")
    print("Image shape:", image.shape)
    print("Data type:", image.dtype)
    print("Saved to:", path)
