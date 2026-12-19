"""Multi-worker routing and dispatch regressions; no actual desktop input."""
import subprocess
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from neuroos.automatic import AutomaticController
from neuroos.missions import MacTools, Mission, MissionExecutor
from neuroos.multi_agent import route_request, execute_tasks, make_site_search
from neuroos.agent_plan import validate_plan, execute_plan
from neuroos_tests.test_automatic import FakeDesktop


def route(goal,auto=True,native=True):
    return route_request(goal, native_agent=native, auto_plan=auto)


class MultiAgentTests(unittest.TestCase):
    def test_shopping_goes_straight_to_results_not_native_agent(self):
        for goal in ["Open Amazon and I want to buy shirts","Open Amazon and buy shirts","Find shirts on Amazon","Search Amazon for shirts","Open Amazon and show me shirts"]:
            mission=route(goal)
            with self.subTest(goal=goal):
                self.assertEqual(mission.kind,"website")
                self.assertEqual(mission.content,"https://www.amazon.in/s?k=shirts")
        mission=route("Open Amazon USA and search for blue shirts & jeans in Chrome")
        self.assertEqual(mission.app,"com.google.Chrome")
        self.assertEqual(urlsplit(mission.content).hostname,"www.amazon.com")
        self.assertEqual(parse_qs(urlsplit(mission.content).query)["k"],["blue shirts & jeans"])

    def test_multi_search_and_open(self):
        mission=route("Open Amazon and search for shirts, then open YouTube and search for Python, then open GitHub")
        self.assertEqual(mission.kind,"launch_batch")
        self.assertEqual([x.content for x in mission.actions],["https://www.amazon.in/s?k=shirts","https://www.youtube.com/results?search_query=Python","https://github.com/"])
        mission=route("Open YouTube and open GitHub and open LinkedIn in Chrome")
        self.assertEqual(len(mission.actions),3)
        self.assertTrue(all(x.app=="com.google.Chrome" for x in mission.actions))
        mission=route("Open Amazon and show me shirts, open YouTube")
        self.assertEqual(len(mission.actions),2)

    def test_website_scoped_search_fallback(self):
        mission=route("Open LinkedIn and search for AI internships")
        self.assertEqual(mission.kind,"website")
        self.assertEqual(parse_qs(urlsplit(mission.content).query)["q"],["site:www.linkedin.com AI internships"])
        mission=route("Open nike.com and find running shoes")
        self.assertEqual(parse_qs(urlsplit(mission.content).query)["q"],["site:nike.com running shoes"])

    def test_multiple_app_workers_and_mixed_goals(self):
        mission=route("Open Notes and create a note, then open Calendar and show this week, then open Amazon and find shirts")
        self.assertEqual(mission.kind,"multi_task")
        self.assertEqual([x.kind for x in mission.actions],["native_gui","native_gui","website"])
        self.assertEqual([x.app for x in mission.actions[:2]],["Notes","Calendar"])
        mission=route("Create a to-do list for tomorrow and open Calendar")
        self.assertEqual([x.kind for x in mission.actions],["agent_plan","open"])
        self.assertEqual(route("Create a to-do list and open Calendar",auto=False).kind,"agent_plan")

    def test_no_unintended_commands_from_chat_or_literal_text(self):
        self.assertEqual(route("How do I create a note and open YouTube?").kind,"answer")
        self.assertEqual(route("Write a note: remember to study and open YouTube").kind,"draft")
        self.assertEqual(route('Write a note: "remember to study and open YouTube" then open GitHub').actions[0].content,"remember to study and open YouTube")
        with self.assertRaises(ValueError):
            route("Open YouTube then send WhatsApp message to Alice: hello")
        with self.assertRaises(ValueError):
            route("Open Finder and delete files")
        with self.assertRaises(ValueError):
            route("Open Notes and create a note then open GitHub",native=False)

    def test_launch_failure_does_not_drop_later_websites(self):
        tools=MacTools(FakeDesktop())
        failed=subprocess.CalledProcessError(1,["open"])
        with patch("neuroos.missions.subprocess.run",side_effect=[None,failed,None]) as run:
            result=MissionExecutor(tools).execute(route("Open Amazon, YouTube, and GitHub in Chrome"),lambda:False,lambda *a:None)
        self.assertEqual(run.call_count,3)
        self.assertEqual([x["status"] for x in result["outcomes"]],["dispatched","unconfirmed","dispatched"])
        self.assertIn("2 of 3",result["summary"])

    def test_controller_executes_queued_native_and_web_tasks(self):
        backend=FakeDesktop()
        tools=MacTools(backend)
        tools.open_website=Mock()
        executor=MissionExecutor(tools)
        ctrl=AutomaticController(":memory:",backend,executor=executor,native_agent=True,auto_plan=True)
        try:
            with patch("neuroos.automatic.execute_native",return_value={"summary":"App task reported","status":"reported_done"}) as native:
                ctrl.command("/api/start",{"goal":"Open Notes and create a note then open Amazon and search for shirts"})
                ctrl.worker.join(5)
                native.assert_called_once()
                tools.open_website.assert_called_once()
                self.assertEqual(ctrl.state()["mission_result"]["summary"],"2 of 2 tasks completed or dispatched")
                self.assertFalse(ctrl.state()["pending_plan"])
        finally:
            ctrl.close()

    def test_ordered_work_stops_after_failure(self):
        executor=MissionExecutor(MacTools(FakeDesktop()))
        executor.tools.open_website=Mock()
        result=execute_tasks(executor,route("Open Notes and create a note then open Amazon and buy shirts"),None,lambda:False,lambda *a:None,Mock(side_effect=RuntimeError("App control failed")))
        executor.tools.open_website.assert_not_called()
        self.assertEqual([o["status"] for o in result["outcomes"]],["unconfirmed","not run"])
        self.assertEqual(result["status"],"failed")

    def test_local_plan_search_tool(self):
        plan={"summary":"Show shopping results","steps":[{"tool":"site_search","target":"Amazon","content":"shirts"}],"remaining":[]}
        executor=MissionExecutor(MacTools(FakeDesktop()))
        executor.tools.open_website=Mock()
        result=execute_plan(executor,plan,"Show shirts on Amazon",lambda:False,lambda *a:None)
        self.assertEqual(result["status"],"reported_done")
        self.assertEqual(executor.tools.open_website.call_args.args[0],"https://www.amazon.in/s?k=shirts")
        with self.assertRaises(ValueError): make_site_search("file:///etc/passwd","shirts")
        with self.assertRaises(ValueError): make_site_search("Amazon","")

    def test_batch_stop_prevents_later_launches(self):
        tools=MacTools(FakeDesktop())
        with patch("neuroos.missions.subprocess.run") as run:
            result=MissionExecutor(tools).execute(route("Open Amazon, YouTube, and GitHub"),lambda:run.call_count>0,lambda *a:None)
        self.assertEqual(run.call_count,1)
        self.assertEqual(result["status"],"stopped")

if __name__=="__main__":
    unittest.main()
