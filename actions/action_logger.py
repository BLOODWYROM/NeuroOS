import json
from pathlib import Path
from datetime import datetime


class ActionLogger:

    def __init__(self):
        Path("logs").mkdir(exist_ok=True)
        self.path = Path("logs/actions.jsonl")

    def log(self, action, parameters, status):

        record = {
            "timestamp": datetime.now().isoformat(),
            "action": action,
            "parameters": parameters,
            "status": status
        }

        with self.path.open("a") as file:
            file.write(json.dumps(record) + "\n")


if __name__ == "__main__":

    logger = ActionLogger()

    logger.log(
        action="initialization",
        parameters={},
        status="success"
    )

    print("Action logged successfully")
