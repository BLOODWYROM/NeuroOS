import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from neuroos.agent_plan import Artifacts, execute_plan, should_plan, validate_plan
from neuroos.automatic import AutomaticController
from neuroos.missions import MacTools, MissionExecutor
from neuroos.planners import LocalModelPlanner
from neuroos.portable import PortableBackend


def plan(*steps, remaining=()):
    return {"summary":"Test mission","steps":[{"tool":t,"target":a,"content":c} for t,a,c in steps],"remaining":list(remaining)}


class PlanTests(unittest.TestCase):
    def test_intent(self):
        for goal in ("Prepare a presentation about computer science", "To-do list for today and tomorrow", "Agent: organize my work", "Create a study plan and open Calendar"):
            self.assertTrue(should_plan(goal),goal)
        for goal in ("Open YouTube", "How do I create a presentation?", "Give my sister best wishes", "Write a note: presentation"):
            self.assertFalse(should_plan(goal),goal)

    def test_validation(self):
        for bad in (plan(("shell","whoami","")),plan(("open_app","/bin/sh","")),plan(("open_website","made-up.example","")),plan(("make_presentation","Deck","# Only slide\n- Test")),plan(*[("answer","","hello")]*9)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_plan(bad,"A test")
        self.assertEqual(validate_plan(plan(("open_website","example.org","")),"Open example.org")["steps"][0]["target"],"example.org")

    def test_artifacts_are_unique_and_html_escaped(self):
        with tempfile.TemporaryDirectory() as d:
            store=Artifacts(d)
            content="# One\n- <script>alert(1)</script>\n# Two\n- Text"
            one=store.create("make_presentation","Example",content)
            two=store.create("make_presentation","Example",content)
            self.assertNotEqual(one,two)
            self.assertIn("&lt;script&gt;",one.read_text())
            self.assertNotIn("<script>",one.read_text())
            todo=store.create("make_todo","Study","## Today\n- Read chapter\n- [ ] Revise")
            self.assertIn("- [ ] Read chapter",todo.read_text())
            self.assertIn("- [ ] Revise",todo.read_text())

    def test_multi_tool_execution(self):
        tools=Mock(spec=MacTools)
        tools.open_app.return_value={"name":"Calendar","bundle":"com.apple.iCal"}
        executor=MissionExecutor(tools)
        request=plan(("open_app","Calendar",""),("web_search","neural networks",""),("make_todo","Study","- Review"),("calculate","2+3",""),remaining=["Physical task"])
        with tempfile.TemporaryDirectory() as d:
            result=execute_plan(executor,request,"Agent: open Calendar, search and plan",lambda:False,lambda *a:None,Artifacts(d))
            tools.open_app.assert_called_once()
            self.assertIn("neural+networks",tools.open_website.call_args.args[0])
            self.assertTrue(Path(result["artifacts"][0]["path"]).is_file())
            self.assertIn("2+3 = 5",result["text"])
            self.assertIn("Physical task",result["text"])
            self.assertEqual(result["status"],"reported_done")

    def test_failure_stops_later_actions(self):
        tools=Mock(spec=MacTools)
        tools.open_app.side_effect=RuntimeError("Launch failed")
        request=plan(("open_app","Calendar",""),("make_todo","Study","- Review"))
        with tempfile.TemporaryDirectory() as d:
            result=execute_plan(MissionExecutor(tools),request,"Agent: try tasks",lambda:False,lambda *a:None,Artifacts(d))
            self.assertEqual(result["status"],"failed")
            self.assertEqual(list(Path(d).iterdir()),[])

    def test_one_review_and_artifact_download(self):
        tools=Mock(spec=MacTools)
        model=LocalModelPlanner("fake")
        model.request=Mock(return_value={"message":{"content":json.dumps(plan(("make_todo","Study","- Review"),("open_app","Calendar","")))}})
        tools.open_app.return_value={"name":"Calendar","bundle":"com.apple.iCal"}
        cwd=os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            os.chdir(d)
            ctrl=AutomaticController(":memory:",PortableBackend("linux"),model,executor=MissionExecutor(tools,model))
            try:
                ctrl.command("/api/start",{"goal":"Create a to-do list and open Calendar"})
                ctrl.worker.join(5)
                pending=ctrl.state()["pending_plan"]
                self.assertEqual(ctrl.state()["status"],"awaiting_approval")
                tools.open_app.assert_not_called()
                self.assertFalse(Path("memory/artifacts").exists())
                with self.assertRaises(ValueError): ctrl.command("/api/approve_plan",{"id":"wrong","allowed":True})
                ctrl.command("/api/approve_plan",{"id":pending["id"],"allowed":True})
                ctrl.worker.join(5)
                tools.open_app.assert_called_once()
                name,body=ctrl.artifact(pending["id"],0)
                self.assertTrue(name.endswith(".md"))
                self.assertIn(b"- [ ] Review",body)
                with self.assertRaises(ValueError): ctrl.artifact("wrong",0)
                with self.assertRaises(ValueError): ctrl.command("/api/approve_plan",{"id":pending["id"],"allowed":True})
            finally:
                ctrl.close()
                os.chdir(cwd)
