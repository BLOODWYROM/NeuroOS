from perception.screen_capture import ScreenCapture
from perception.ocr_engine import OCREngine
from perception.advanced_gui_detector import AdvancedGUIDetector


class PerceptionFusion:

    def __init__(self):

        self.ocr = OCREngine()
        self.gui = AdvancedGUIDetector()

    def contains(self, bbox, point):

        x, y, w, h = bbox
        px, py = point

        return (
            x <= px < x + w
            and y <= py < y + h
        )

    def analyze(self, image):

        text_results = self.ocr.detect_text(image)

        gui_results = self.gui.detect(image)

        elements = [
            {**item, "words": []}
            for item in gui_results
        ]

        unmatched_text = []

        for word in text_results:

            matches = [
                element for element in elements
                if self.contains(
                    element["bbox"],
                    word["center"]
                )
            ]

            if matches:

                best = min(
                    matches,
                    key=lambda item: item["area"]
                )

                best["words"].append(word)

            else:
                unmatched_text.append(word)

        for index, element in enumerate(elements):

            words = sorted(
                element["words"],
                key=lambda word: (
                    word["bbox"][1] // 15,
                    word["bbox"][0]
                )
            )

            element["id"] = index + 1

            element["label"] = " ".join(
                word["text"] for word in words
            )

        return {
            "screen_width": image.shape[1],
            "screen_height": image.shape[0],
            "elements": elements,
            "unmatched_text": unmatched_text
        }


if __name__ == "__main__":

    image = ScreenCapture().capture()

    fusion = PerceptionFusion()

    state = fusion.analyze(image)

    for element in state["elements"]:

        print(
            element["id"],
            element["type"],
            element["label"],
            element["center"]
        )

    print("\nTotal elements:", len(state["elements"]))
    print("Unmatched words:", len(state["unmatched_text"]))
