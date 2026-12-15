import time

from perception.screen_capture import ScreenCapture
from perception.ocr_engine import OCREngine
from perception.text_locator import TextLocator

from actions.coordinate_mapper import CoordinateMapper
from actions.mouse_controller import MouseController


def run():

    target = input("Enter target word: ").strip()

    if not target:
        print("No target provided")
        return

    print("Switch to the target window.")
    print("Capturing screen in 5 seconds...")

    time.sleep(5)

    image = ScreenCapture().capture()

    results = OCREngine().detect_text(image)

    matches = TextLocator().find(results, target)

    if not matches:
        print("Target not found")
        return

    if len(matches) != 1:
        print("Multiple matches found. Action cancelled.")
        return

    best = matches[0]

    if best["confidence"] < 85:
        print("Confidence too low. Action cancelled.")
        return

    mapper = CoordinateMapper(image)

    x, y = mapper.to_screen(*best["center"])

    mouse = MouseController()

    mouse.move(x, y)

    actual_x, actual_y = mouse.get_position()

    success = (
        abs(actual_x - x) <= 2
        and abs(actual_y - y) <= 2
    )

    print("Target:", best["text"])
    print("Confidence:", best["confidence"])
    print("Mouse coordinates:", (x, y))
    print("Movement verified:", success)


if __name__ == "__main__":
    run()
