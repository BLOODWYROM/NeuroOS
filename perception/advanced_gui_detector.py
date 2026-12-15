import cv2
import math

from perception.geometry import non_max_suppression
from perception.screen_capture import ScreenCapture


class AdvancedGUIDetector:

    def preprocess(self, image):

        gray = cv2.cvtColor(
            image, cv2.COLOR_BGR2GRAY
        )

        blurred = cv2.GaussianBlur(
            gray, (5, 5), 0
        )

        edges = cv2.Canny(blurred, 50, 150)

        kernel = cv2.getStructuringElement(
            cv2.MORPH_RECT, (3, 3)
        )

        closed = cv2.morphologyEx(
            edges,
            cv2.MORPH_CLOSE,
            kernel
        )

        return closed

    def classify(
        self,
        aspect_ratio,
        circularity,
        area
    ):

        if area > 50000:
            return "panel_candidate"

        if circularity > 0.8:
            return "circular_candidate"

        if 0.8 <= aspect_ratio <= 1.2:
            return "icon_candidate"

        if aspect_ratio >= 3:
            return "horizontal_candidate"

        if aspect_ratio >= 1.2:
            return "button_candidate"

        return "unknown"

    def detect(self, image):

        processed = self.preprocess(image)

        contours, _ = cv2.findContours(
            processed,
            cv2.RETR_LIST,
            cv2.CHAIN_APPROX_SIMPLE
        )

        results = []

        image_h, image_w = image.shape[:2]

        for contour in contours:

            x, y, w, h = cv2.boundingRect(contour)

            box_area = w * h

            if box_area < 300:
                continue

            if box_area > image_w * image_h * 0.8:
                continue

            if w < 15 or h < 10:
                continue

            contour_area = cv2.contourArea(contour)

            perimeter = cv2.arcLength(contour, True)

            aspect_ratio = w / h

            rectangularity = contour_area / box_area

            circularity = (
                4 * math.pi * contour_area /
                perimeter ** 2
                if perimeter > 0 else 0
            )

            if rectangularity < 0.35:
                continue

            element_type = self.classify(
                aspect_ratio,
                circularity,
                box_area
            )

            results.append({
                "type": element_type,
                "bbox": [x, y, w, h],
                "center": [
                    x + w // 2,
                    y + h // 2
                ],
                "area": box_area,
                "aspect_ratio": round(aspect_ratio, 3),
                "rectangularity": round(rectangularity, 3),
                "circularity": round(circularity, 3),
                "score": rectangularity
            })

        return non_max_suppression(
            results,
            threshold=0.5
        )


if __name__ == "__main__":

    image = ScreenCapture().capture()

    detector = AdvancedGUIDetector()

    results = detector.detect(image)

    for item in results:
        print(item)

    print("\nTotal candidates:", len(results))
