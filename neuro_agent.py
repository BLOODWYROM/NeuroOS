import time

from agents.task_planner import TaskPlanner
from agents.agent_runner import AgentRunner


def main():

    print("=" * 45)
    print("NEUROOS AGENT V0.1")
    print("Intelligent Task Execution Engine")
    print("=" * 45)

    target = input(
        "\nEnter text to locate on screen: "
    ).strip()

    if not target:

        print("No target provided")

        return

    planner = TaskPlanner()

    plan = planner.create_plan(target)

    print("\nGenerated action plan:")

    for index, action in enumerate(plan, 1):

        print(index, action.to_dict())

    approval = input(
        "\nApprove mouse movement? (y/n): "
    ).strip().lower()

    if approval != "y":

        print("Task cancelled")

        return

    print("\nSwitch to target window within 5 seconds.")

    time.sleep(5)

    runner = AgentRunner()

    runner.run(plan)


if __name__ == "__main__":

    main()
