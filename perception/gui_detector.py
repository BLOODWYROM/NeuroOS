import cv2

from perception.screen_capture import ScreenCapture


class GUIDetector:

    def preprocess(self, image):

        gray = cv2.cvtColor(
            image,
            cv2.COLOR_BGR2GRAY
        )

        blurred = cv2.GaussianBlur(
            gray,
            (5, 5),
            0
        )

        edges = cv2.Canny(
            blurred,
            50,
            150
        )

        return edges

    def detect(self, image):

        edges = self.preprocess(image)

        contours, _ = cv2.findContours(
            edges,
            cv2.RETR_EXTERNAL,
            cv2.CHAIN_APPROX_SIMPLE
        )

        results = []

        for contour in contours:

            x, y, w, h = cv2.boundingRect(contour)

            area = w * h

            if area < 300:
                continue

            if w < 15 or h < 10:
                continue

            results.append({
                "type": "gui_candidate",
                "bbox": [x, y, w, h],
                "center": [
                    x + w // 2,
                    y + h // 2
                ],
                "area": area
            })

        return results


if __name__ == "__main__":

    image = ScreenCapture().capture()

    detector = GUIDetector()

    results = detector.detect(image)

    for result in results:
        print(result)

    print("\nTotal GUI candidates:", len(results))
