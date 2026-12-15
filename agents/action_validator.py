import math

from agents.action_schema import Action, ActionType


class ActionValidator:

    def validate(self, action):

        if not isinstance(action, Action):
            return False, "Invalid action object"

        if not isinstance(action.action, ActionType):
            return False, "Unsupported action"

        if action.action == ActionType.MOVE:

            if not isinstance(action.target, str):
                return False, "Invalid target"

            if not action.target.strip():
                return False, "Missing target"

            if len(action.target) > 200:
                return False, "Target is too long"

        if action.action == ActionType.WAIT:

            if not isinstance(action.duration, (int, float)):
                return False, "Invalid duration"

            if not math.isfinite(action.duration):
                return False, "Invalid duration"

            if not 0 <= action.duration <= 10:
                return False, "Wait must be 0-10 seconds"

        return True, "Action approved"


if __name__ == "__main__":

    validator = ActionValidator()

    valid = Action(ActionType.MOVE, "Settings")

    invalid = Action(ActionType.MOVE)

    print(validator.validate(valid))
    print(validator.validate(invalid))
