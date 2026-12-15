import time

from agents.action_schema import ActionType
from agents.action_validator import ActionValidator
from agents.target_selector import TargetSelector
from agents.verifier import ActionVerifier

from perception.screen_capture import ScreenCapture
from perception.perception_fusion import PerceptionFusion

from actions.mouse_controller import MouseController
from actions.coordinate_mapper import CoordinateMapper


class ActionExecutor:

    def __init__(self):

        self.capture = ScreenCapture()
        self.fusion = PerceptionFusion()
        self.mouse = MouseController()

        self.validator = ActionValidator()
        self.selector = TargetSelector()
        self.verifier = ActionVerifier()

    def execute(self, action):

        valid, message = self.validator.validate(action)

        if not valid:

            return {
                "success": False,
                "message": message
            }

        if action.action == ActionType.OBSERVE:

            image = self.capture.capture()

            state = self.fusion.analyze(image)

            return {
                "success": True,
                "elements": len(state["elements"]),
                "words": len(state["unmatched_text"])
            }

        if action.action == ActionType.WAIT:

            time.sleep(action.duration)

            return {
                "success": True,
                "message": "Wait completed"
            }

        if action.action == ActionType.FINISH:

            return {
                "success": True,
                "message": "Task completed"
            }

        if action.action == ActionType.MOVE:

            image = self.capture.capture()

            state = self.fusion.analyze(image)

            target = self.selector.select(
                state,
                action.target
            )

            if target is None:

                return {
                    "success": False,
                    "message": "Target missing or ambiguous"
                }

            mapper = CoordinateMapper(image)

            x, y = mapper.to_screen(
                *target["center"]
            )

            self.mouse.move(x, y)

            actual = self.mouse.get_position()

            verification = self.verifier.verify_position(
                (x, y),
                actual
            )

            return {
                **verification,
                "message": "Mouse position checked"
            }

        return {
            "success": False,
            "message": "Unsupported action"
        }
