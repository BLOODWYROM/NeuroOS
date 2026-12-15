import cv2
from pathlib import Path

from perception.screen_capture import ScreenCapture
from perception.ocr_engine import OCREngine


def visualize(image, results):

    output = image.copy()

    for result in results:

        x, y, w, h = result["bbox"]

        text = result["text"]
        confidence = result["confidence"]

        cv2.rectangle(
            output,
            (x, y),
            (x + w, y + h),
            (0, 255, 0),
            2
        )

        label = f"{text} {confidence:.0f}"

        cv2.putText(
            output,
            label,
            (x, max(y - 5, 12)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.4,
            (0, 255, 0),
            1
        )

    return output


if __name__ == "__main__":

    image = ScreenCapture().capture()

    results = OCREngine().detect_text(image)

    output = visualize(image, results)

    Path("screenshots").mkdir(exist_ok=True)

    if not cv2.imwrite(
        "screenshots/ocr_result.png", output
    ):
        raise IOError("Could not save OCR image")

    print("Detected words:", len(results))
    print("OCR visualization saved")
