import pyautogui

def capture_screen():
    screenshot = pyautogui.screenshot()
    screenshot.save("screen.png")
    print("Screen captured successfully!")

capture_screen()
