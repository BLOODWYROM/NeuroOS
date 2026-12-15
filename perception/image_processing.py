import cv2

from perception.screen_capture import ScreenCapture


class ImageProcessor:

    def grayscale(self, image):

        return cv2.cvtColor(
            image,
            cv2.COLOR_BGR2GRAY
        )

    def blur(self, image):

        return cv2.GaussianBlur(
            image,
            (5, 5),
            0
        )

    def detect_edges(self, image):

        gray = self.grayscale(image)

        blurred = self.blur(gray)

        return cv2.Canny(
            blurred,
            100,
            200
        )


if __name__ == "__main__":

    capture = ScreenCapture()
    processor = ImageProcessor()

    image = capture.capture()

    gray = processor.grayscale(image)
    blurred = processor.blur(image)
    edges = processor.detect_edges(image)

    cv2.imwrite("screenshots/original.png", image)
    cv2.imwrite("screenshots/grayscale.png", gray)
    cv2.imwrite("screenshots/blurred.png", blurred)
    cv2.imwrite("screenshots/edges.png", edges)

    print("Image processing completed")
