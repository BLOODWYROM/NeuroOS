import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image
from neuroos.backends import DemoBackend, evaluate
from neuroos.memory import Memory
from neuroos.perception import find_target, from_legacy, screen_point, screenshot_difference
from neuroos.planners import CommandPlanner, DemoPlanner, LocalModelPlanner, PlanningContext
from neuroos.policy import Policy
from neuroos.runtime import Agent
from neuroos.schema import Action, ActionKind, Element, Observation, Result


class FakeLive(DemoBackend):
    live = True
    mode = "test-live"

    def __init__(self):
        super().__init__()
        self.calls = []
        self.result = Result(True, "Mock dispatched")

    def execute(self, action, before):
        self.calls.append(action)
        return self.result


def drive(agent, limit=50):
    for _ in range(limit):
        if agent.status != "running":
            break
        agent.step()
    return agent.status


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.memory = Memory(":memory:")
        self.backend = DemoBackend()
        self.agent = Agent(self.backend, DemoPlanner(), self.memory)

    def tearDown(self):
        self.memory.close()

    def test_note(self):
        self.agent.start("Create a note: Ship NeuroOS")
        self.assertEqual(drive(self.agent), "completed")
        self.assertEqual(self.backend.saved, "Ship NeuroOS")
        self.assertEqual(self.memory.summary()["statuses"], {"completed": 1})

    def test_calculation(self):
        self.agent.start("Calculate 12 * 8 + 5")
        self.assertEqual(drive(self.agent), "completed")
        self.assertEqual(self.backend.answer, "101")

    def test_replan_after_second_calculation(self):
        self.agent.start("Calculate 2 + 3")
        self.assertEqual(drive(self.agent), "completed")
        self.agent.start("Calculate 7 / 2")
        self.assertEqual(drive(self.agent), "completed")
        self.assertEqual(self.backend.answer, "3.5")

    def test_focus_toggle(self):
        for goal, expected in [("Enable focus mode", True), ("Disable focus mode", False)]:
            self.agent.start(goal)
            self.assertEqual(drive(self.agent), "completed")
            self.assertEqual(self.backend.focus, expected)

    def test_unsupported_goal_stops(self):
        self.agent.start("Launch an unspecified app")
        self.assertEqual(drive(self.agent), "failed")
        self.assertEqual(self.agent.recoveries, 3)

    def test_invalid_calculation(self):
        self.agent.start("Calculate 1 / 0")
        self.assertEqual(drive(self.agent), "failed")
        self.assertIsNone(self.backend.answer)

    def test_stop(self):
        self.agent.start("Enable focus mode")
        self.agent.stop()
        self.agent.step()
        self.assertEqual(self.agent.status, "stopped")
        self.assertEqual(self.backend.app, "Home")

    def test_step_budget(self):
        self.agent.max_steps = 1
        self.agent.start("Create a note: example")
        self.assertEqual(drive(self.agent), "failed")

    def test_active_run_cannot_be_replaced(self):
        self.agent.start("Enable focus mode")
        with self.assertRaises(RuntimeError):
            self.agent.start("Disable focus mode")


class SafetyTests(unittest.TestCase):
    def setUp(self):
        self.memory = Memory(":memory:")
        self.backend = FakeLive()
        self.agent = Agent(self.backend, CommandPlanner(), self.memory)

    def tearDown(self):
        self.memory.close()

    def test_no_live_input_without_approval(self):
        self.agent.start("click Notes")
        self.agent.step()
        self.assertEqual(self.agent.status, "awaiting_approval")
        self.assertEqual(self.backend.calls, [])
        self.agent.step()
        self.assertEqual(self.backend.calls, [])
        self.agent.approve(True)
        self.assertEqual(len(self.backend.calls), 1)
        self.assertEqual(drive(self.agent), "reported_done")

    def test_denial_stops(self):
        self.agent.start("click Notes")
        self.agent.step()
        self.agent.approve(False)
        self.assertEqual(self.agent.status, "stopped")
        self.assertEqual(self.backend.calls, [])

    def test_stale_recovery_requires_new_approval(self):
        self.backend.result = Result(False, "Changed screen, not dispatched", retryable=True)
        self.agent.start("click Notes")
        self.agent.step()
        self.agent.approve(True)
        self.assertEqual(self.agent.status, "running")
        self.agent.step()
        self.assertEqual(self.agent.status, "awaiting_approval")
        self.assertEqual(len(self.backend.calls), 1)

    def test_unknown_dispatch_never_retried(self):
        self.backend.result = Result(False, "Unknown outcome")
        self.agent.start("click Notes")
        self.agent.step()
        self.agent.approve(True)
        self.agent.step()
        self.assertEqual(self.agent.status, "failed")
        self.assertEqual(len(self.backend.calls), 1)

    def test_policy_rejects_invalid_actions(self):
        obs = self.backend.observe()
        for action in [
            Action(ActionKind.CLICK, target="unknown"),
            Action(ActionKind.TYPE, text="text\nenter"),
            Action(ActionKind.TYPE, text="x"*1001),
            Action(ActionKind.PRESS, key="command"),
            Action(ActionKind.WAIT, seconds=math.nan),
            Action(ActionKind.WAIT, seconds=4),
            Action(ActionKind.FINISH, text="unexpected"),
        ]:
            with self.subTest(action=action), self.assertRaises(ValueError):
                Policy().validate(action, obs)

    def test_sqlite_does_not_persist_goal_or_typed_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"audit.db"
            mem = Memory(path)
            agent = Agent(DemoBackend(), DemoPlanner(), mem)
            agent.start("Create a note: UNIQUE_PRIVATE_MARKER_0123")
            drive(agent)
            mem.close()
            self.assertNotIn(b"UNIQUE_PRIVATE_MARKER_0123", path.read_bytes())

    def test_schema_rejects_extra_fields(self):
        with self.assertRaises(ValueError):
            Action.from_dict({"kind":"click","x":12,"y":18})
        with self.assertRaises(ValueError):
            Action.from_dict({"kind":"wait","seconds":True})


class PerceptionTests(unittest.TestCase):
    def test_retina_mapping(self):
        element = Element("1","Settings","button",(900,500,200,100))
        self.assertEqual(screen_point(element,(2000,1200),(1000,600)), (500,275))

    def test_ambiguous_target_rejected(self):
        elements = (Element("a","Save","button",(0,0,10,10)),
                    Element("b","Save","button",(30,30,10,10)))
        with self.assertRaises(ValueError):
            find_target(elements, "save")

    def test_visual_difference(self):
        a = Image.new("RGB",(100,100),"black")
        b = Image.new("RGB",(100,100),"white")
        self.assertEqual(screenshot_difference(a,a),0)
        self.assertEqual(screenshot_difference(a,b),1)

    def test_legacy_adapter(self):
        state = {"screen_width":100,"screen_height":100,
                 "elements":[{"label":"Notes","type":"button_candidate","bbox":[10,10,40,20],"score":.9}],
                 "unmatched_text":[{"text":"Settings","bbox":[10,60,40,20],"confidence":90}]}
        elements = from_legacy(state)
        self.assertEqual({e.label for e in elements},{"Notes","Settings"})
        self.assertEqual(len({e.id for e in elements}),2)

    def test_evaluator_never_runs_code(self):
        self.assertEqual(evaluate("(2+3)*4"),"20")
        for text in ("__import__('os')", "2**100000", "1e1000", "True"):
            with self.subTest(text=text), self.assertRaises((ValueError, ArithmeticError)):
                evaluate(text)


class ModelAdapterTests(unittest.TestCase):
    def test_local_model_payload_and_validation(self):
        obs = DemoBackend().observe()
        planner = LocalModelPlanner("local-model", vision=True)
        planner.request = Mock(return_value={"message":{"content":json.dumps({"kind":"click","target":"notes","reason":"Open Notes"})}})
        action = planner.next_action(PlanningContext("Open Notes",obs,()))
        self.assertEqual(action.target,"notes")
        payload = planner.request.call_args.args[0]
        self.assertIn("images",payload["messages"][1])
        self.assertEqual(payload["model"],"local-model")
        self.assertIn("untrusted",payload["messages"][0]["content"])

    def test_invalid_model_output_fails_closed(self):
        planner = LocalModelPlanner("local-model")
        planner.request = Mock(return_value={"message":{"content":"not json"}})
        with self.assertRaises(ValueError):
            planner.next_action(PlanningContext("Open Notes",DemoBackend().observe(),()))
