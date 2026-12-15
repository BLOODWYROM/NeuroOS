import json

from pathlib import Path
from datetime import datetime, timezone

from perception.screen_capture import ScreenCapture
from perception.perception_fusion import PerceptionFusion


class ScreenState:

    def __init__(self):

        self.capture = ScreenCapture()
        self.fusion = PerceptionFusion()

    def observe(self):

        image = self.capture.capture()

        state = self.fusion.analyze(image)

        state["timestamp"] = datetime.now(
            timezone.utc
        ).isoformat()

        return state

    def save(self, state):

        path = Path("memory/screen_state.json")

        path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with path.open("w") as file:

            json.dump(
                state,
                file,
                indent=4
            )

        return path


if __name__ == "__main__":

    engine = ScreenState()

    state = engine.observe()

    path = engine.save(state)

    print("Screen state generated")
    print("Elements:", len(state["elements"]))
    print("Saved to:", path)
