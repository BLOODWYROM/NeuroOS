import pyautogui
import time

pyautogui.FAILSAFE = True

width, height = pyautogui.size()

print("Screen width:", width)
print("Screen height:", height)

time.sleep(3)

pyautogui.moveTo(width // 2, height // 2, duration=1)

print("Mouse moved to screen center.")
