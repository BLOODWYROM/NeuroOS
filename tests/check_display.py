import pyautogui

from perception.screen_capture import ScreenCapture

image = ScreenCapture().capture()

image_height, image_width = image.shape[:2]

screen_width, screen_height = pyautogui.size()

scale_x = image_width / screen_width
scale_y = image_height / screen_height

print("Logical screen:", screen_width, screen_height)

print("Screenshot:", image_width, image_height)

print("Scale X:", scale_x)
print("Scale Y:", scale_y)
