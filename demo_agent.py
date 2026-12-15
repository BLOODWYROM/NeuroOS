import time

from perception.screen_capture import ScreenCapture
from actions.coordinate_mapper import CoordinateMapper
from actions.mouse_controller import MouseController
from actions.action_logger import ActionLogger


capture = ScreenCapture()
mouse = MouseController()
logger = ActionLogger()

image = capture.capture()

mapper = CoordinateMapper(image)

height, width = image.shape[:2]

x, y = mapper.to_screen(width // 2, height // 2)

print("Screen observed")
print("Target coordinates:", x, y)
print("Moving mouse in 3 seconds...")

time.sleep(3)

try:
    mouse.move(x, y)

    actual_x, actual_y = mouse.get_position()

    success = (
        abs(actual_x - x) <= 2
        and abs(actual_y - y) <= 2
    )

    status = "success" if success else "failed"

    logger.log(
        action="mouse_move",
        parameters={
            "x": x,
            "y": y,
            "actual_x": actual_x,
            "actual_y": actual_y
        },
        status=status
    )

    print("Action status:", status)

except Exception as error:

    logger.log(
        action="mouse_move",
        parameters={"x": x, "y": y},
        status="error"
    )

    print("Action failed:", error)
