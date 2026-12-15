import time
from actions.keyboard_controller import KeyboardController

keyboard = KeyboardController()

print("Switch to a blank TextEdit document.")
print("Typing will begin in 10 seconds.")

time.sleep(10)

keyboard.type_text(
    "Hello! I am NeuroOS.",
    interval=0.08
)

keyboard.press("enter")

keyboard.type_text(
    "My keyboard automation module is working.",
    interval=0.05
)

print("Typing test completed")
