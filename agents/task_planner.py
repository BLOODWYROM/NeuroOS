from agents.action_schema import Action, ActionType


class TaskPlanner:

    def create_plan(self, target):

        if not target.strip():
            raise ValueError("Target cannot be empty")

        return [

            Action(
                action=ActionType.OBSERVE
            ),

            Action(
                action=ActionType.MOVE,
                target=target
            ),

            Action(
                action=ActionType.FINISH
            )
        ]


if __name__ == "__main__":

    planner = TaskPlanner()

    plan = planner.create_plan("Settings")

    for step, action in enumerate(plan, 1):

        print(step, action.to_dict())
