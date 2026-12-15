import cv2
import pytesseract
from pytesseract import Output

from perception.screen_capture import ScreenCapture


class OCREngine:

    def __init__(self, language="eng"):
        self.language = language

    def preprocess(self, image):
        return cv2.cvtColor(
            image,
            cv2.COLOR_BGR2GRAY
        )

    def extract_text(self, image):

        return pytesseract.image_to_string(
            self.preprocess(image),
            lang=self.language,
            config="--oem 3 --psm 11"
        ).strip()

    def detect_text(self, image, min_confidence=60):

        processed = self.preprocess(image)

        data = pytesseract.image_to_data(
            processed,
            lang=self.language,
            config="--oem 3 --psm 11",
            output_type=Output.DICT
        )

        results = []

        for i in range(len(data["text"])):

            text = data["text"][i].strip()
            confidence = float(data["conf"][i])

            if not text or confidence < min_confidence:
                continue

            x = int(data["left"][i])
            y = int(data["top"][i])
            w = int(data["width"][i])
            h = int(data["height"][i])

            results.append({
                "text": text,
                "confidence": confidence,
                "bbox": [x, y, w, h],
                "center": [
                    x + w // 2,
                    y + h // 2
                ]
            })

        return results


if __name__ == "__main__":

    image = ScreenCapture().capture()

    ocr = OCREngine()

    results = ocr.detect_text(image)

    for result in results:
        print(result)

    print("\nTotal words detected:", len(results))
