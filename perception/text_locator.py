import sys

from perception.screen_capture import ScreenCapture
from perception.ocr_engine import OCREngine


class TextLocator:

    def find(self, results, target):

        target = target.strip().casefold()

        if not target:
            raise ValueError("Target cannot be empty")

        matches = [
            item for item in results
            if item["text"].casefold() == target
        ]

        matches.sort(
            key=lambda item: item["confidence"],
            reverse=True
        )

        return matches


if __name__ == "__main__":

    target = sys.argv[1] if len(sys.argv) > 1 else "Settings"

    image = ScreenCapture().capture()

    results = OCREngine().detect_text(image)

    matches = TextLocator().find(results, target)

    if matches:

        print("Target found:", target)
        print("Number of matches:", len(matches))
        print("Best match:", matches[0])

    else:
        print("Target not found:", target)
