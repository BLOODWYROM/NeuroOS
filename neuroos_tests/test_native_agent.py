import json
import unittest
from unittest.mock import Mock, patch

from neuroos.native_agent import MacAX, Node, parse_native, parse_action, run_agent
from neuroos.missions import Cancelled

FRONT={"name":"Notes","bundle":"com.apple.Notes","pid":123}

def action(kind,target="",text="",reason="test"):
    return {"action":kind,"target":target,"text":text,"reason":reason}


class FakeAX:
    def __init__(self):
        self.data={
            "app":{"AXFocusedWindow":"window"},
            "window":{"AXRole":"AXWindow","AXTitle":"Notes","AXChildren":["new","editor","secret","delete"]},
            "new":{"AXRole":"AXButton","AXTitle":"New Note","AXEnabled":True},
            "editor":{"AXRole":"AXTextArea","AXTitle":"Note body","AXValue":""},
            "secret":{"AXRole":"AXTextField","AXSubrole":"AXSecureTextField","AXTitle":"Password","AXValue":"do not read"},
            "delete":{"AXRole":"AXButton","AXTitle":"Delete Note","AXEnabled":True}
        }
        self.calls=[]
        self.reads=[]
        self.trusted=True

    def AXIsProcessTrusted(self): return self.trusted
    def AXUIElementCreateApplication(self,pid): return "app"
    def AXUIElementSetMessagingTimeout(self,*args): return 0
    def AXUIElementCopyAttributeValue(self,ref,attribute,_):
        self.reads.append((ref,attribute))
        return (0,self.data.get(ref,{}).get(attribute))
    def AXUIElementIsAttributeSettable(self,ref,attribute,_): return (0,ref=="editor")
    def AXUIElementCopyActionNames(self,ref,_): return (0,["AXPress"])
    def AXUIElementPerformAction(self,ref,kind):
        self.calls.append(("press",ref))
        return 0
    def AXUIElementSetAttributeValue(self,ref,attribute,value):
        self.calls.append(("set",ref,value))
        self.data[ref][attribute]=value
        return 0


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.backend=Mock()
        self.backend.frontmost.return_value=FRONT
        self.api=FakeAX()
        self.driver=MacAX(self.backend,FRONT,lambda:False,api=self.api)

    def test_intent(self):
        self.assertEqual(parse_native("Control Notes: create a note"),("Notes","create a note"))
        self.assertEqual(parse_native("Open Notes and write a new note"),("Notes","write a new note"))
        self.assertIsNone(parse_native("Open Calendar and Notes"))

    def test_reads_only_safe_controls(self):
        nodes=self.driver.snapshot()
        self.assertEqual([n.label for n in nodes],["New Note","Note body"])
        self.assertNotIn(("secret","AXValue"),self.api.reads)

    def test_real_action_adapter_is_scoped_to_fresh_ref(self):
        nodes=self.driver.snapshot()
        self.driver.perform(action("press",nodes[0].id),nodes[0])
        self.driver.perform(action("set_text",nodes[1].id,"Hello"),nodes[1])
        self.assertEqual(self.api.calls,[("press","new"),("set","editor","Hello")])
        self.assertEqual(self.api.data["editor"]["AXValue"],"Hello")

    def test_refuses_stale_target_and_existing_text(self):
        nodes=self.driver.snapshot()
        self.api.data["editor"]["AXValue"]="existing"
        with self.assertRaisesRegex(RuntimeError,"target changed"):
            self.driver.perform(action("set_text",nodes[1].id,"new text"),nodes[1])
        current=self.driver.snapshot()[1]
        with self.assertRaisesRegex(ValueError,"already contains"):
            self.driver.perform(action("set_text",current.id,"new text"),current)
        self.assertFalse(self.api.calls)

    def test_refuses_changed_foreground_window_and_permission(self):
        self.driver.snapshot()
        self.backend.frontmost.return_value={**FRONT,"pid":987}
        with self.assertRaisesRegex(RuntimeError,"foreground"):
            self.driver.snapshot()
        self.backend.frontmost.return_value=FRONT
        self.api.data["app"]["AXFocusedWindow"]="other"
        with self.assertRaisesRegex(RuntimeError,"window changed"):
            self.driver.snapshot()
        self.api.trusted=False
        with self.assertRaises(PermissionError): self.driver.snapshot()
        self.assertFalse(self.api.calls)

    def test_modal_blocks_actions_even_if_title_is_blocked(self):
        self.api.data["window"]["AXChildren"].append("dialog")
        self.api.data["dialog"]={"AXRole":"AXSheet","AXTitle":"Delete Document"}
        with self.assertRaisesRegex(RuntimeError,"dialog"):
            self.driver.snapshot()
        self.assertFalse(self.api.calls)

    def test_policy_rejects_unknown_and_sensitive_control(self):
        nodes=self.driver.snapshot()
        with self.assertRaises(ValueError): parse_action(action("press","99"),nodes)
        forbidden=Node("x","x","AXButton","Send","",False,True,True)
        with self.assertRaises(ValueError): parse_action(action("press","x"),[forbidden])
        with self.assertRaises(ValueError): MacAX(self.backend,{"name":"Terminal","bundle":"com.apple.Terminal","pid":12},lambda:False,api=self.api)

    def test_actual_multi_action_loop_mocked_model(self):
        model=Mock(model="fake")
        responses=[action("press","0.0"),action("set_text","0.1","A note"),action("finish")]
        model.request.side_effect=[{"message":{"content":json.dumps(a)}} for a in responses]
        with patch("neuroos.native_agent.time.sleep"):
            result=run_agent(self.driver,model,"create a note",lambda:False,lambda *a:None)
        self.assertEqual(result["status"],"reported_done")
        self.assertEqual(self.api.calls,[("press","new"),("set","editor","A note")])
        self.assertEqual(model.request.call_count,3)

    def test_cancellation_stops_before_dispatch_after_planning(self):
        model=Mock(model="fake")
        cancelled=[False]
        def response(*a):
            cancelled[0]=True
            return {"message":{"content":json.dumps(action("press","0.0"))}}
        model.request.side_effect=response
        with self.assertRaises(Cancelled):
            run_agent(self.driver,model,"create note",lambda:cancelled[0],lambda *a:None)
        self.assertFalse(self.api.calls)
