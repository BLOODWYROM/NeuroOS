"""Fail-closed, per-action checks. No shell, files, network or credential tools."""
import math
from .schema import Action, ActionKind, Observation


class Policy:
    MAX_TEXT = 1000
    KEY_ALLOWLIST = {"enter", "tab", "escape", "backspace", "space", "up", "down", "left", "right"}

    def validate(self, action: Action, obs: Observation) -> None:
        if not isinstance(action.kind, ActionKind):
            raise ValueError("Unknown action")
        if len(action.reason) > 400 or len(action.target) > 100:
            raise ValueError("Action fields exceed limits")
        if action.kind in (ActionKind.CLICK, ActionKind.MOVE):
            if not action.target:
                raise ValueError("A current element ID is required")
            e = obs.target(action.target)
            x, y, w, h = e.bbox
            iw, ih = obs.image.size
            if min(x, y) < 0 or min(w, h) <= 0 or x + w > iw or y + h > ih:
                raise ValueError("Invalid target bounds")
        elif action.target:
            raise ValueError("Unexpected target")
        if action.kind == ActionKind.TYPE:
            if not action.text or len(action.text) > self.MAX_TEXT or not all(c.isprintable() for c in action.text):
                raise ValueError("Only bounded printable text is allowed")
        elif action.text:
            raise ValueError("Unexpected text")
        if action.kind == ActionKind.PRESS:
            if action.key not in self.KEY_ALLOWLIST:
                raise ValueError("Key not permitted")
        elif action.key:
            raise ValueError("Unexpected key")
        if action.kind == ActionKind.WAIT:
            if not math.isfinite(action.seconds) or not 0.1 <= action.seconds <= 3:
                raise ValueError("Wait must be between 0.1 and 3 seconds")
        elif action.seconds != 0:
            raise ValueError("Unexpected duration")

    def needs_approval(self, action: Action, *, live: bool) -> bool:
        return live and action.kind in {ActionKind.CLICK, ActionKind.MOVE, ActionKind.TYPE, ActionKind.PRESS}
