import pyautogui


class KeyboardController:

    def __init__(self):
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.2

    def type_text(self, text, interval=0.05):
        if not text.isascii():
            raise ValueError("Only ASCII text is supported")
        pyautogui.write(text, interval=interval)

    def press(self, key):
        pyautogui.press(key)

    def shortcut(self, *keys):
        pyautogui.hotkey(*keys)

    def select_all(self):
        self.shortcut("command", "a")

    def copy(self):
        self.shortcut("command", "c")

    def paste(self):
        self.shortcut("command", "v")


if __name__ == "__main__":
    keyboard = KeyboardController()
    print("Keyboard controller initialized")
