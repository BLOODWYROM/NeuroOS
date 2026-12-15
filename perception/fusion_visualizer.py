import cv2

from pathlib import Path

from perception.screen_capture import ScreenCapture
from perception.perception_fusion import PerceptionFusion


image = ScreenCapture().capture()

state = PerceptionFusion().analyze(image)

output = image.copy()

for element in state["elements"]:

    x, y, w, h = element["bbox"]

    color = (
        (0, 255, 0)
        if element["label"]
        else (255, 180, 0)
    )

    cv2.rectangle(
        output,
        (x, y),
        (x + w, y + h),
        color,
        2
    )

    label = (
        f'{element["id"]}: '
        f'{element["label"] or element["type"]}'
    )

    cv2.putText(
        output,
        label[:50],
        (x, max(12, y - 5)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.4,
        color,
        1
    )

for word in state["unmatched_text"]:

    x, y, w, h = word["bbox"]

    cv2.rectangle(
        output,
        (x, y),
        (x + w, y + h),
        (0, 255, 255),
        1
    )

Path("screenshots").mkdir(exist_ok=True)

path = "screenshots/fused_perception.png"

if not cv2.imwrite(path, output):
    raise IOError("Could not save visualization")

print("Fusion visualization saved:", path)
