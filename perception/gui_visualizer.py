import cv2
from pathlib import Path

from perception.screen_capture import ScreenCapture
from perception.gui_detector import GUIDetector


image = ScreenCapture().capture()

detector = GUIDetector()

results = detector.detect(image)

output = image.copy()

for i, result in enumerate(results):

    x, y, w, h = result["bbox"]

    cx, cy = result["center"]

    cv2.rectangle(
        output,
        (x, y),
        (x + w, y + h),
        (0, 255, 0),
        2
    )

    cv2.circle(
        output,
        (cx, cy),
        3,
        (0, 0, 255),
        -1
    )

    cv2.putText(
        output,
        f"GUI {i + 1}",
        (x, max(y - 5, 12)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.4,
        (0, 255, 0),
        1
    )

Path("screenshots").mkdir(exist_ok=True)

if not cv2.imwrite(
    "screenshots/gui_detection.png",
    output
):
    raise IOError("Could not save image")

print("GUI candidates:", len(results))
print("Visualization saved successfully")
