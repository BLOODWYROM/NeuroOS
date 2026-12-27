"""Local planner boundary, exact observed control checks, and auth tests."""
import copy
import unittest
from unittest.mock import patch

from neuroos.mac_control import plan_mac, validate_context, validate_proposal, _GATE
from neuroos_tests import test_native_voice


CONTEXT = {"goal":"Write a draft","app":"TextEdit","window":"Untitled",
           "elements":[{"id":1,"role":"AXTextArea","label":"Document","value":"","actions":["set_text"]},
                       {"id":2,"role":"AXButton","label":"Save","value":"","actions":["press"]}],
           "history":[]}


class PlannerTests(unittest.TestCase):
    def test_observed_control_only(self):
        for bad in [{"action":"shell","text":"ls"},{"action":"press","element":3},
                    {"action":"press","element":1},{"action":"press","element":True},
                    {"action":"press","element":2,"command":"ls"},
                    {"action":"set_text","element":1,"text":"a"*4001},
                    {"action":"set_text","element":1,"text":"x\0y"}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_proposal(bad, CONTEXT)
        step={"action":"set_text","element":1,"text":"Draft"}
        self.assertEqual(validate_proposal(step,CONTEXT),step)

    def test_untrusted_context_and_limits(self):
        for mutation in (lambda x:x["elements"].append(copy.deepcopy(x["elements"][0])),
                         lambda x:x["elements"][0].update(actions=["shell"]),
                         lambda x:x.update(history=["x"]*13),
                         lambda x:x.update(goal="x"*6001),
                         lambda x:x["elements"][0].update(actions=[{}])):
            context=copy.deepcopy(CONTEXT)
            mutation(context)
            with self.assertRaises(ValueError):
                validate_context(context)

    @patch("neuroos.mac_control.worker_status")
    @patch("neuroos.mac_control.LocalModelPlanner")
    def test_local_model_contract(self, planner, status):
        status.return_value={"state":"online","capabilities":{"default_model":"qwen2.5:3b-instruct","model_port":11434}}
        planner.return_value.request.return_value={"message":{"content":'{"action":"set_text","element":1,"text":"Draft"}'}}
        self.assertEqual(plan_mac("unused",CONTEXT)["text"],"Draft")
        planner.assert_called_once_with("qwen2.5:3b-instruct",port=11434,timeout=55)
        payload=planner.return_value.request.call_args.args[0]
        self.assertIn("untrusted data",payload["messages"][0]["content"])
        self.assertEqual(payload["format"],"json")
        planner.return_value.request.return_value={"message":{"content":'{"action":"press","element":1}'}}
        with self.assertRaisesRegex(RuntimeError,"No action dispatched"):
            plan_mac("unused",CONTEXT)
        status.return_value["capabilities"]["default_model"]="model:cloud"
        with self.assertRaisesRegex(RuntimeError,"local Floki model"):
            plan_mac("unused",CONTEXT)

    def test_concurrent_planner_is_bounded(self):
        self.assertTrue(_GATE.acquire(blocking=False))
        try:
            with self.assertRaisesRegex(RuntimeError,"already running"):
                plan_mac("unused",CONTEXT)
        finally:
            _GATE.release()


class MacHTTPTests(unittest.TestCase):
    setUp = test_native_voice.NativeVoiceTests.setUp
    request = test_native_voice.NativeVoiceTests.request
    @patch("neuroos.mac_control.worker_status",return_value={"state":"offline","capabilities":{}})
    def test_mac_plan_auth_and_offline(self, _):
        self.assertEqual(self.request("POST","/api/work/mac-plan",CONTEXT)[0],403)
        status,data=self.request("POST","/api/work/mac-plan",CONTEXT,True)
        self.assertEqual(status,400)
        self.assertIn("local Floki model",data["error"])
        status,_=self.request("POST","/api/work/mac-plan",{"command":"osascript"},True)
        self.assertEqual(status,400)

    @patch("neuroos.mac_control.plan_mac",return_value={"action":"press","element":2})
    def test_plan_is_proposal_only(self,plan):
        status,data=self.request("POST","/api/work/mac-plan",CONTEXT,True)
        self.assertEqual(status,200)
        self.assertEqual(data,{"action":"press","element":2})
        plan.assert_called_once()
