import pyautogui


class MouseController:

    def __init__(self):
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.2

    def get_screen_size(self):
        return pyautogui.size()

    def get_position(self):
        return pyautogui.position()

    def validate(self, x, y):
        width, height = self.get_screen_size()

        if not (0 <= x < width and 0 <= y < height):
            raise ValueError("Coordinates outside screen")

    def move(self, x, y, duration=0.5):
        self.validate(x, y)
        pyautogui.moveTo(x, y, duration=duration)

    def click(self, x, y):
        self.move(x, y)
        pyautogui.click()

    def double_click(self, x, y):
        self.move(x, y)
        pyautogui.doubleClick(interval=0.1)

    def right_click(self, x, y):
        self.move(x, y)
        pyautogui.rightClick()

    def scroll(self, amount):
        pyautogui.scroll(amount)


if __name__ == "__main__":

    mouse = MouseController()

    print("Mouse controller initialized")
    print("Screen size:", mouse.get_screen_size())
    print("Mouse position:", mouse.get_position())
