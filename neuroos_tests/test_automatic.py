"""Automatic workflows tested without sending real Mac input."""
import http.client
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from neuroos.automatic import AutomaticController
from neuroos.backends import DemoBackend
from neuroos.missions import Cancelled, MacTools, Mission, MissionExecutor, parse_mission
from neuroos.planners import LocalModelPlanner, PlanningContext
from neuroos.schema import ActionKind, Observation
from neuroos.server import make_server


class FakeDesktop(DemoBackend):
    def __init__(self):
        super().__init__()
        self.active = {"name":"TextEdit","bundle":"com.apple.TextEdit","pid":10}
        self.pg = Mock()
        self.captures = 0

    def frontmost(self):
        return dict(self.active)

    def observe(self):
        self.captures += 1
        obs=super().observe()
        return Observation(obs.image,obs.elements,{"frontmost":self.frontmost()},obs.latency_ms)


class MissionParsingTests(unittest.TestCase):
    def test_exact_text_and_quoted_task(self):
        for goal,text in [
            ('Type "Hello, I am NeuroOS" into the open document.',"Hello, I am NeuroOS"),
            ("Write a note: Hello world","Hello world"),
            ("type abc","abc"),
            ("Create a note: Hello\nWorld","Hello\nWorld"),
        ]:
            with self.subTest(goal=goal):
                self.assertEqual(parse_mission(goal),Mission("draft",text,"textedit"))

    def test_app_launch_and_arithmetic(self):
        self.assertEqual(parse_mission("Open Google Chrome."),Mission("open",app="google chrome"))
        self.assertEqual(parse_mission("Open Calculator and calculate 12 * 8 + 5"),Mission("calculate","12*8+5","calculator"))

    def test_spoken_open_and_search(self):
        examples = [
            ("Hey NeuroOS, can you open up YouTube for me?", Mission("website", "https://www.youtube.com/")),
            ("Open GitHub.", Mission("website", "https://github.com/")),
            ("Go to example dot com", Mission("website", "https://example.com/")),
            ("Open https://example.org/docs?x=1", Mission("website", "https://example.org/docs?x=1")),
            ("Open Terminal", Mission("open", app="terminal")),
            ("Open app Xcode", Mission("open_named", app="Xcode")),
            ("Open Notion", Mission("open_named", app="Notion")),
            ("Search YouTube for Python tutorials", Mission("website","https://www.youtube.com/results?search_query=Python+tutorials")),
            ("Search the web for AI internships in India.", Mission("website","https://www.google.com/search?q=AI+internships+in+India")),
            ("Calculate 12 times 8 plus 5.", Mission("calculate","12*8+5","calculator")),
            ("Write a note that says hello world", Mission("draft","hello world","textedit")),
        ]
        for goal, expected in examples:
            with self.subTest(goal=goal):
                self.assertEqual(parse_mission(goal),expected)

    def test_disallowed_launch_arguments_and_urls(self):
        for goal in [
            "Open -a Terminal", "Open Terminal --args -c whoami",
            "Open /Applications/Xcode.app", "Open Finder and delete everything",
            "Open javascript:alert(1)", "Open file:///etc/passwd",
            "Open https://user:password@example.com", "Open https://example.com:1234/",
            "Open https://127.0.0.1/", "Open example.com and run a command",
            "Open https://example.com\\@evil.com", "Open http://example.com",
        ]:
            with self.subTest(goal=goal), self.assertRaises(ValueError):
                parse_mission(goal)

    def test_generated_draft(self):
        self.assertEqual(parse_mission("Write three sentences about Python").kind,"generate_draft")

    def test_unsupported_or_unsafe_operations_rejected(self):
        for goal in ["Delete files","Send an email","Open /Applications/Terminal.app","Run sudo rm -rf /","Open Finder and delete everything","Calculate __import__('os')"]:
            with self.subTest(goal=goal),self.assertRaises(ValueError):
                parse_mission(goal)

    def test_bad_calculation_rejected(self):
        for goal in ["Calculate 2/0","Calculate (1+", "Calculate 10**10"]:
            with self.subTest(goal=goal),self.assertRaises(ValueError):
                parse_mission(goal)


class NativeWorkflowTests(unittest.TestCase):
    def test_draft_creates_unique_file_and_launches_textedit(self):
        backend=FakeDesktop()
        with tempfile.TemporaryDirectory() as tmp,patch("neuroos.missions.subprocess.run") as run:
            tools=MacTools(backend,tmp)
            first,front=tools.draft("Hello, NeuroOS",lambda:False)
            second,_=tools.draft("Different content",lambda:False)
            self.assertNotEqual(first,second)
            self.assertEqual(first.read_text(),"Hello, NeuroOS")
            self.assertEqual(second.read_text(),"Different content")
            self.assertEqual(front["bundle"],"com.apple.TextEdit")
            self.assertEqual(run.call_args.args[0],["/usr/bin/open","-b","com.apple.TextEdit",str(second)])
            self.assertEqual(first.stat().st_mode & 0o777,0o600)
            backend.pg.write.assert_not_called()

    @patch("neuroos.missions.subprocess.run")
    def test_website_dispatched_as_one_argument_and_not_verified(self,run):
        tools=MacTools(FakeDesktop())
        result=MissionExecutor(tools).execute(parse_mission("Open YouTube"),lambda:False,lambda *a:None)
        self.assertEqual(run.call_args.args[0],["/usr/bin/open","https://www.youtube.com/"])
        self.assertEqual(result["status"],"reported_done")
        self.assertIsNone(result["app"])
        self.assertEqual(result["url"],"https://www.youtube.com/")

    @patch("neuroos.missions.subprocess.run")
    def test_dynamic_app_launch_exact_name(self,run):
        backend=FakeDesktop()
        backend.active={"name":"Xcode","bundle":"com.apple.dt.Xcode","pid":30}
        result=MissionExecutor(MacTools(backend)).execute(parse_mission("Open Xcode"),lambda:False,lambda *a:None)
        self.assertEqual(run.call_args.args[0],["/usr/bin/open","-a","Xcode"])
        self.assertEqual(result["status"],"completed")

    @patch("neuroos.missions.subprocess.run")
    def test_native_revalidates_launch_arguments(self,run):
        tools=MacTools(FakeDesktop())
        with self.assertRaises(ValueError): tools.open_named("-a Terminal",lambda:False)
        with self.assertRaises(ValueError): tools.open_website("file:///tmp/foo",lambda:False)
        with self.assertRaises(Cancelled): tools.open_website("https://example.com",lambda:True)
        run.assert_not_called()

    def test_textedit_launch_failure_preserves_verified_draft(self):
        backend=FakeDesktop()
        with tempfile.TemporaryDirectory() as directory:
            tools=MacTools(backend,directory)
            tools.open_app=Mock(side_effect=RuntimeError("Could not focus"))
            result=MissionExecutor(tools).execute(Mission("draft","Keep this","textedit"),lambda:False,lambda *a:None)
            self.assertEqual(result["status"],"reported_done")
            self.assertEqual(Path(result["path"]).read_text(),"Keep this")
            self.assertEqual(len(list(Path(directory).iterdir())),1)

    def test_cancellation_before_draft(self):
        with tempfile.TemporaryDirectory() as tempdir:
            with self.assertRaises(Cancelled):
                MacTools(FakeDesktop(),tempdir).draft("x",lambda:True)
            self.assertEqual(list(Path(tempdir).iterdir()),[])

    @patch("neuroos.missions.time.sleep",return_value=None)
    @patch("neuroos.missions.subprocess.run")
    def test_calculator_input_restricted_to_foreground_app(self, run, sleep):
        backend=FakeDesktop()
        backend.active={"name":"Calculator","bundle":"com.apple.calculator","pid":22}
        tools=MacTools(backend)
        answer,front=tools.calculate("12*8+5",lambda:False)
        self.assertEqual(answer,"101")
        self.assertEqual(front["name"],"Calculator")
        self.assertEqual("".join(c.args[0] for c in backend.pg.write.call_args_list),"12*8+5")
        self.assertEqual([c.args[0] for c in backend.pg.press.call_args_list],["escape","enter"])

    @patch("neuroos.missions.time.sleep",return_value=None)
    def test_calculator_stops_on_focus_change(self,sleep):
        backend=FakeDesktop()
        tools=MacTools(backend)
        front={"name":"Calculator","bundle":"com.apple.calculator","pid":22}
        tools.open_app=Mock(return_value=front)
        with self.assertRaises(RuntimeError):
            tools.calculate("12*8+5",lambda:False)
        backend.pg.write.assert_not_called()
        backend.pg.press.assert_not_called()

    def test_model_draft_has_no_screen_or_executable_actions(self):
        backend=FakeDesktop()
        model=LocalModelPlanner("fake-local")
        model.request=Mock(return_value={"message":{"content":json.dumps({"text":"An example draft."})}})
        executor=MissionExecutor(MacTools(backend),model)
        self.assertEqual(executor.generate("Draft a short note"),"An example draft.")
        payload=model.request.call_args.args[0]
        self.assertNotIn("images",payload["messages"][1])
        self.assertEqual(set(payload["format"]["properties"]),{"text"})

    def test_model_rejects_extra_actions(self):
        model=LocalModelPlanner("fake-local")
        model.request=Mock(return_value={"message":{"content":json.dumps({"text":"X","action":"open"})}})
        with self.assertRaises(RuntimeError):
            MissionExecutor(MacTools(FakeDesktop()),model).generate("Draft a note")

    def test_supervised_exact_input_bypasses_model(self):
        backend=FakeDesktop()
        model=LocalModelPlanner("fake-local")
        model.request=Mock(side_effect=AssertionError("Explicit text must not invoke the model"))
        action=model.next_action(PlanningContext('Type "Hello, I am NeuroOS" into the open document.',backend.observe(),()))
        self.assertEqual(action.kind,ActionKind.TYPE)
        self.assertEqual(action.text,"Hello, I am NeuroOS")


class FakeExecutor:
    def __init__(self, backend):
        self.backend=backend
        self.calls=[]
    def execute(self, mission, cancelled, progress):
        self.calls.append(mission)
        progress("plan","success","Routed one mission")
        if cancelled(): raise Cancelled("Cancelled")
        progress("draft","success","Verified new local draft")
        return {"summary":"Created draft","app":"TextEdit","bundle":"com.apple.TextEdit","text":mission.content,"status":"completed"}


def wait_finished(ctrl):
    deadline=time.monotonic()+5
    while ctrl.state()["live"]["busy"]:
        if time.monotonic()>deadline: raise AssertionError("controller stuck")
        time.sleep(.01)
    return ctrl.state()


class AutomaticControllerTests(unittest.TestCase):
    def setUp(self):
        self.backend=FakeDesktop()
        self.executor=FakeExecutor(self.backend)
        self.ctrl=AutomaticController(":memory:",self.backend,executor=self.executor)
    def tearDown(self):
        self.ctrl.close()

    def test_start_is_only_approval_and_runs_once(self):
        self.assertEqual(self.backend.captures,0)
        self.ctrl.command("/api/start",{"goal":"Write a note: Hi"})
        state=wait_finished(self.ctrl)
        self.assertEqual(state["status"],"completed")
        self.assertIsNone(state["live"]["approval_id"])
        self.assertEqual(state["mission_result"]["text"],"Hi")
        self.assertEqual(len(self.executor.calls),1)
        self.assertTrue(state["live"]["preview_available"])
        self.assertTrue(self.ctrl.screen().startswith(b"\x89PNG"))

    def test_open_named_does_not_capture_private_app(self):
        self.ctrl.command("/api/start",{"goal":"Open app Xcode"})
        state=wait_finished(self.ctrl)
        self.assertEqual(state["status"],"completed")
        self.assertEqual(self.backend.captures,0)
        self.assertFalse(state["live"]["preview_available"])

    def test_reject_approval_and_unsupported_goal(self):
        with self.assertRaises(ValueError):
            self.ctrl.command("/api/approve",{"approval_id":"x","allowed":True})
        with self.assertRaises(ValueError):
            self.ctrl.command("/api/start",{"goal":"Delete all files"})
        self.assertEqual(self.executor.calls,[])

    def test_cancel_while_worker_running(self):
        started=threading.Event()
        def blocked(mission,cancelled,progress):
            started.set()
            while not cancelled(): time.sleep(.01)
            raise Cancelled("Cancelled before action")
        self.executor.execute=blocked
        self.ctrl.command("/api/start",{"goal":"Write a note: Hi"})
        self.assertTrue(started.wait(2))
        self.ctrl.command("/api/stop",{})
        self.assertEqual(wait_finished(self.ctrl)["status"],"stopped")
        self.assertEqual(self.backend.captures,0)

    def test_preview_error_does_not_reverse_success(self):
        self.backend.observe=Mock(side_effect=RuntimeError("Preview failed"))
        self.ctrl.command("/api/start",{"goal":"Write a note: Hi"})
        state=wait_finished(self.ctrl)
        self.assertEqual(state["status"],"completed")
        self.assertFalse(state["live"]["preview_available"])
        self.assertIn("preview",state["live"]["notice"].lower())

    def test_automatic_http_start_and_completion_no_approval(self):
        server,_=make_server(0,":memory:",controller=self.ctrl)
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        def request(method,path,data=None,headers=None):
            conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=4)
            try:
                conn.request(method,path,json.dumps(data) if data is not None else None,headers or {})
                resp=conn.getresponse();return resp.status,resp.read()
            finally: conn.close()
        try:
            code,html=request("GET","/")
            self.assertIn(b'id="voiceMic"',html)
            self.assertIn(b'/voice.js',html)
            self.assertEqual(request("GET","/voice.js")[0],200)
            token=re.search(rb'name="neuroos-token" content="([^"]+)"',html).group(1).decode()
            hdr={"Origin":f"http://127.0.0.1:{server.server_port}","Content-Type":"application/json","X-NeuroOS-Token":token}
            self.assertEqual(request("POST","/api/start",{"goal":"Write a note: Test"},hdr)[0],200)
            state=wait_finished(self.ctrl)
            self.assertEqual(state["status"],"completed")
            self.assertEqual(request("POST","/api/approve",{"approval_id":"x","allowed":True},hdr)[0],400)
            self.assertTrue(json.loads(request("GET","/api/state")[1])["live"]["automatic"])
        finally:
            server.shutdown();server.server_close();t.join()
