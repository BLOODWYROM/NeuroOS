from dataclasses import dataclass
from enum import Enum


class ActionType(str, Enum):

    OBSERVE = "observe"
    MOVE = "move"
    WAIT = "wait"
    FINISH = "finish"


@dataclass
class Action:

    action: ActionType
    target: str = ""
    duration: float = 1.0

    def to_dict(self):

        return {
            "action": self.action.value,
            "target": self.target,
            "duration": self.duration
        }


if __name__ == "__main__":

    action = Action(
        action=ActionType.MOVE,
        target="Settings"
    )

    print(action.to_dict())
