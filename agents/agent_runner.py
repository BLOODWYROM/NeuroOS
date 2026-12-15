import time

from agents.action_schema import ActionType
from agents.action_executor import ActionExecutor


class AgentRunner:

    def __init__(self):

        self.executor = ActionExecutor()

    def run(self, plan):

        for index, action in enumerate(plan, 1):

            print(
                f"\nStep {index}:",
                action.action.value
            )

            try:

                result = self.executor.execute(action)

                if (
                    not result["success"]
                    and action.action == ActionType.MOVE
                ):

                    print("Retrying with fresh observation")

                    time.sleep(1)

                    result = self.executor.execute(action)

            except Exception as error:

                print("Execution stopped:", error)

                return False

            print(result)

            if not result["success"]:

                print("Task failed. Stopping safely.")

                return False

            if action.action == ActionType.FINISH:

                print("Task completed successfully")

                return True

        return False
