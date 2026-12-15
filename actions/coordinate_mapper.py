import pyautogui
from perception.screen_capture import ScreenCapture


class CoordinateMapper:

    def __init__(self, image):

        self.image_height, self.image_width = image.shape[:2]

        self.screen_width, self.screen_height = pyautogui.size()

        self.scale_x = self.image_width / self.screen_width
        self.scale_y = self.image_height / self.screen_height

    def to_screen(self, x, y):

        if not (0 <= x < self.image_width and
                0 <= y < self.image_height):
            raise ValueError("Invalid image coordinates")

        screen_x = int(x / self.scale_x)
        screen_y = int(y / self.scale_y)

        return screen_x, screen_y


if __name__ == "__main__":

    image = ScreenCapture().capture()

    mapper = CoordinateMapper(image)

    print("Image width:", mapper.image_width)
    print("Image height:", mapper.image_height)

    print("Screen width:", mapper.screen_width)
    print("Screen height:", mapper.screen_height)

    print("Scale X:", mapper.scale_x)
    print("Scale Y:", mapper.scale_y)

    x = mapper.image_width // 2
    y = mapper.image_height // 2

    print("Image centre:", (x, y))
    print("Mouse centre:", mapper.to_screen(x, y))
