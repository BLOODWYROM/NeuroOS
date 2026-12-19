"""Longer native workflows, guarded window transitions and app handoffs."""
import json
import unittest
from unittest.mock import Mock, patch

from neuroos.agent_plan import execute_plan, plan_request, validate_plan
from neuroos.automatic import AutomaticController
from neuroos.missions import APPS, MacTools, MissionExecutor
from neuroos.multi_agent import route_request
from neuroos.native_agent import MacAX, parse_action, run_agent, MAX_NATIVE_STEPS
from neuroos_tests.test_native_agent import FakeAX, FRONT, action
from neuroos_tests.test_automatic import FakeDesktop


def route(goal):
    return route_request(goal,native_agent=True,auto_plan=True)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.backend=Mock()
        self.backend.frontmost.return_value=FRONT
        self.api=FakeAX()
        self.driver=MacAX(self.backend,FRONT,lambda:False,api=self.api)

    def test_same_app_task_stays_together_and_return_to_app(self):
        mission=route('Open Notes and create a note then write "Study AI" then switch to Calendar and show this week then return to Notes and show the note')
        self.assertEqual(mission.kind,"multi_task")
        self.assertEqual([x.app for x in mission.actions],["Notes","Calendar","Notes"])
        self.assertEqual(mission.actions[0].content,'create a note then write "Study AI"')
        self.assertEqual(mission.actions[1].content,"show this week")

    def test_app_target_after_action_and_explicit_planning(self):
        mission=route("Create a note in Notes then add a reminder in Reminders")
        self.assertEqual([x.app for x in mission.actions],["Notes","Reminders"])
        self.assertEqual(route("Agent: write a note in Notes, then view Calendar").kind,"agent_plan")
        self.assertEqual(route("Open Amazon, YouTube and GitHub in Chrome").kind,"launch_batch")

    def test_window_opened_by_navigation_is_rebound(self):
        first=self.driver.snapshot()
        self.api.data["new-window"]={"AXRole":"AXWindow","AXTitle":"New Note","AXChildren":["new-editor"]}
        self.api.data["new-editor"]={"AXRole":"AXTextArea","AXTitle":"Note body","AXValue":""}
        def press(ref,kind):
            self.api.calls.append(("press",ref))
            self.api.data["app"]["AXFocusedWindow"]="new-window"
            return 0
        self.api.AXUIElementPerformAction=press
        self.assertIn("new same-app window", self.driver.perform(action("press",first[0].id),first[0]))
        self.assertEqual(self.driver.window_changes,1)
        current=self.driver.snapshot()
        self.assertEqual([n.ref for n in current],["new-editor"])
        with self.assertRaisesRegex(RuntimeError,"target changed"):
            self.driver.perform(action("press",first[0].id),first[0])

    def test_app_switch_during_action_is_not_followed(self):
        first=self.driver.snapshot()[0]
        def press(*a):
            self.backend.frontmost.return_value={**FRONT,"name":"Calendar","bundle":"com.apple.iCal","pid":222}
            return 0
        self.api.AXUIElementPerformAction=press
        with self.assertRaisesRegex(RuntimeError,"foreground app changed"):
            self.driver.perform(action("press",first.id),first)

    def test_modal_window_opened_by_action_is_not_followed(self):
        first=self.driver.snapshot()[0]
        def press(*a):
            self.api.data["app"]["AXFocusedWindow"]="modal"
            self.api.data["modal"]={"AXRole":"AXWindow","AXModal":True}
            return 0
        self.api.AXUIElementPerformAction=press
        with self.assertRaisesRegex(RuntimeError,"modal"):
            self.driver.perform(action("press",first.id),first)

    def test_menus_select_and_scroll_only_if_advertised(self):
        d=self.api.data
        d["app"]["AXMenuBar"]="menubar"
        d["menubar"]={"AXRole":"AXMenuBar","AXChildren":["file"]}
        d["file"]={"AXRole":"AXMenuBarItem","AXTitle":"File","AXChildren":["newmenu","quit"]}
        d["newmenu"]={"AXRole":"AXMenuItem","AXTitle":"New Document"}
        d["quit"]={"AXRole":"AXMenuItem","AXTitle":"Quit Notes"}
        d["window"]["AXChildren"].append("row")
        d["row"]={"AXRole":"AXRow","AXTitle":"Study","AXSelected":False}
        self.api.AXUIElementIsAttributeSettable=lambda ref,attr,_:(0,(ref,attr) in {("editor","AXValue"),("row","AXSelected")})
        self.api.AXUIElementCopyActionNames=lambda ref,_:(0,["AXScrollToVisible"] if ref=="row" else ["AXPress"])
        nodes=self.driver.snapshot()
        self.assertIn("New Document",[n.label for n in nodes])
        self.assertNotIn("Quit Notes",[n.label for n in nodes])
        row=next(n for n in nodes if n.ref=="row")
        self.assertTrue(row.selectable)
        self.assertIn("scroll_to",row.navigation)
        self.assertIn("selection readback verified",self.driver.perform(action("select",row.id),row))
        row=next(n for n in self.driver.snapshot() if n.ref=="row")
        self.driver.perform(action("scroll_to",row.id),row)
        with self.assertRaises(ValueError):
            parse_action(action("scroll_down",row.id),[row])

    def test_append_only_to_unchanged_mission_owned_field(self):
        editor=self.driver.snapshot()[1]
        with self.assertRaises(ValueError):
            parse_action(action("append_text",editor.id,"next"),[editor])
        self.driver.perform(action("set_text",editor.id,"First"),editor)
        editor=self.driver.snapshot()[1]
        self.assertTrue(editor.owned)
        self.driver.perform(action("append_text",editor.id,"\nSecond"),editor)
        self.assertEqual(self.api.data["editor"]["AXValue"],"First\nSecond")
        self.api.data["editor"]["AXValue"]="Changed externally"
        editor=self.driver.snapshot()[1]
        self.assertFalse(editor.owned)
        with self.assertRaises(ValueError):
            self.driver.perform(action("append_text",editor.id,"Third"),editor)

    def test_unverified_write_stops_without_retry(self):
        editor=self.driver.snapshot()[1]
        self.api.AXUIElementSetAttributeValue=Mock(return_value=0)
        with self.assertRaisesRegex(RuntimeError,"could not be read back"):
            self.driver.perform(action("set_text",editor.id,"Expected"),editor)
        self.api.AXUIElementSetAttributeValue.assert_called_once()

    def test_model_native_plan_requires_explicit_app_and_optin(self):
        plan={"summary":"Work in two apps","steps":[{"tool":"native_task","target":"Notes","content":"Create a note"},{"tool":"native_task","target":"Calendar","content":"Show this week"}],"remaining":[]}
        with self.assertRaises(ValueError):
            validate_plan(plan,"Notes and Calendar")
        with self.assertRaises(ValueError):
            validate_plan(plan,"Notes",native_agent=True)
        self.assertEqual(validate_plan(plan,"Notes and Calendar",native_agent=True),plan)
        model=Mock(model="fake")
        model.request.return_value={"message":{"content":json.dumps(plan)}}
        self.assertEqual(plan_request(model,"Agent: create a note in Notes and view Calendar",lambda:False,lambda *a:None,native_agent=True),plan)
        executor=MissionExecutor(MacTools(FakeDesktop()),model)
        with patch("neuroos.native_agent.execute_native",return_value={"summary":"App result","status":"reported_done"}) as native:
            result=execute_plan(executor,plan,"Notes and Calendar",lambda:False,lambda *a:None,native_agent=True)
        self.assertEqual([c.args[1] for c in native.call_args_list],["Notes","Calendar"])
        self.assertEqual(result["status"],"reported_done")

    def test_full_controller_app_handoffs_use_verified_foreground(self):
        backend=FakeDesktop()
        model=Mock(model="fake")
        responses=[action("press","0.0"),action("set_text","0.1","Study AI"),action("finish"),action("finish"),action("finish")]
        model.request.side_effect=[{"message":{"content":json.dumps(a)}} for a in responses]
        tools=MacTools(backend)
        launches=[]
        apis={}
        def open_app(key,cancelled,path=None):
            name,bundle=APPS[key]
            launches.append(key)
            backend.active={"name":name,"bundle":bundle,"pid":100+list(APPS).index(key)}
            return backend.frontmost()
        tools.open_app=Mock(side_effect=open_app)
        executor=MissionExecutor(tools,model)
        ctrl=AutomaticController(":memory:",backend,model,executor=executor,native_agent=True,auto_plan=True)
        def new_driver(backend,front,cancelled):
            api=apis.setdefault(front["bundle"],FakeAX())
            return MacAX(backend,front,cancelled,api=api)
        try:
            with patch("neuroos.native_agent.MacAX",side_effect=new_driver),patch("neuroos.native_agent.time.sleep"):
                ctrl.command("/api/start",{"goal":"Open Notes and create a note then write Study AI then switch to Calendar and show this week then return to Notes and show the note"})
                ctrl.worker.join(5)
                result=ctrl.state()["mission_result"]
                self.assertEqual(result["summary"],"3 of 3 tasks completed or dispatched")
                self.assertEqual(launches,["notes","calendar","notes"])
                self.assertEqual(apis["com.apple.Notes"].data["editor"]["AXValue"],"Study AI")
        finally:
            ctrl.close()


if __name__=="__main__":
    unittest.main()
