import cv2


class TemplateMatcher:

    def find(self, image, template, threshold=0.8):

        if template is None:
            raise ValueError("Template could not be loaded")

        gray = cv2.cvtColor(
            image, cv2.COLOR_BGR2GRAY
        )

        if template.ndim == 3:
            template = cv2.cvtColor(
                template, cv2.COLOR_BGR2GRAY
            )

        h, w = template.shape[:2]

        if h > gray.shape[0] or w > gray.shape[1]:
            raise ValueError("Template exceeds image size")

        if template.std() < 1e-6:
            raise ValueError("Template has no visual variation")

        result = cv2.matchTemplate(
            gray,
            template,
            cv2.TM_CCOEFF_NORMED
        )

        _, max_score, _, max_location = cv2.minMaxLoc(
            result
        )

        if max_score < threshold:
            return None

        x, y = max_location

        return {
            "bbox": [x, y, w, h],
            "center": [
                x + w // 2,
                y + h // 2
            ],
            "similarity": float(max_score)
        }
