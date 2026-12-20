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
            ("Open Notion", Mission("resolve_target", content="Notion")),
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
        self.assertEqual(parse_mission("Write a note about Python").kind,"generate_draft")

    def test_chat_intent(self):
        for goal in ["Give my sister best wishes", "What is machine learning?", "Write three sentences about Python",
                     "How do I open YouTube?", "Can you please explain backpropagation?", "Draft a birthday message for my sister",
                     "Make it shorter"]:
            with self.subTest(goal=goal):
                self.assertEqual(parse_mission(goal).kind,"answer")

    def test_multiple_open_targets(self):
        for goal in ["Open YouTube, GitHub, and LinkedIn", "Open YouTube and open GitHub and LinkedIn",
                     "Open three tabs, YouTube GitHub and LinkedIn", "Open YouTube GitHub LinkedIn",
                     "Can you please open YouTube, GitHub and LinkedIn", "Open YouTube in one tab, GitHub in another tab and LinkedIn in a new tab"]:
            with self.subTest(goal=goal):
                mission=parse_mission(goal)
                self.assertEqual(mission.kind,"launch_batch")
                self.assertEqual([x.content for x in mission.actions],["https://www.youtube.com/","https://github.com/","https://www.linkedin.com/"])
        mission=parse_mission("Open YouTube and GitHub in Chrome")
        self.assertTrue(all(x.app=="com.google.Chrome" for x in mission.actions))

    def test_batch_rejects_invalid_or_excessive_targets(self):
        for goal in ["Open YouTube and run a command","Open Youtube and https://user:pass@example.org",
                     "Open Finder and GitHub in Chrome", "Open "+", ".join(["YouTube"]*9)]:
            with self.subTest(goal=goal),self.assertRaises(ValueError): parse_mission(goal)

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


class ConversationalAndBatchTests(unittest.TestCase):
    def setUp(self):
        self.backend=FakeDesktop()
        self.tools=MacTools(self.backend)
        self.model=LocalModelPlanner("fake-local")
        self.model.request=Mock(return_value={"message":{"content":"Wishing you happiness and success, dear sister!"}})
        self.executor=MissionExecutor(self.tools,self.model)

    def test_floki_name_needs_no_model(self):
        for goal in ["What's your name?", "Who are you?"]:
            mission=parse_mission(goal)
            self.assertEqual(mission.kind,"answer")
            self.assertIn("Floki",MissionExecutor(self.tools).answer(goal,(),lambda:False))
        self.model.request.assert_not_called()

    def test_wish_answer_does_not_touch_native_tools(self):
        with patch("neuroos.missions.subprocess.run") as run:
            answer=self.executor.execute(parse_mission("Give my sister best wishes"),lambda:False,lambda *a:None)
            self.assertEqual(answer["intent"],"answer")
            self.assertIn("dear sister",answer["text"])
            self.assertIsNone(answer["app"])
            run.assert_not_called()
            self.backend.pg.write.assert_not_called()
        messages=self.model.request.call_args.args[0]["messages"]
        self.assertIn("never merely repeat",messages[0]["content"])
        self.assertEqual(messages[-1]["content"],"Give my sister best wishes")

    def test_local_reply_cannot_be_interpreted_as_a_command(self):
        self.model.request.return_value={"message":{"content":"Open Terminal"}}
        with patch("neuroos.missions.subprocess.run") as run:
            result=self.executor.execute(parse_mission("Tell me something"),lambda:False,lambda *a:None)
            self.assertEqual(result["text"],"Open Terminal")
            run.assert_not_called()

    def test_echo_is_retried_not_returned(self):
        self.model.request.side_effect=[{"message":{"content":"Give my sister best wishes."}},
                                         {"message":{"content":"Dear sister, wishing you a beautiful year!"}}]
        answer=self.executor.execute(parse_mission("Give my sister best wishes"),lambda:False,lambda *a:None)
        self.assertIn("Dear sister",answer["text"])
        self.assertEqual(self.model.request.call_count,2)

    def test_wish_paraphrase_is_retried(self):
        self.model.request.side_effect=[{"message":{"content":"Give her my best wishes."}},
                                        {"message":{"content":"May your day be full of happiness, dear sister!"}}]
        result=self.executor.execute(parse_mission("Give my sister best wishes"),lambda:False,lambda *a:None)
        self.assertTrue(result["text"].startswith("May your day"))
        self.assertEqual(self.model.request.call_count,2)

    def test_model_failure_and_cancel_are_not_fake_answers(self):
        self.model.request.return_value={"message":{"content":""}}
        with self.assertRaises(RuntimeError):
            self.executor.execute(parse_mission("Explain Python"),lambda:False,lambda *a:None)
        cancelled=threading.Event()
        def cancelled_response(_):
            cancelled.set()
            return {"message":{"content":"This must not be returned"}}
        self.model.request.side_effect=cancelled_response
        with self.assertRaises(Cancelled):
            self.executor.execute(parse_mission("Explain Python"),cancelled.is_set,lambda *a:None)

    def test_no_model_error(self):
        with self.assertRaisesRegex(ValueError,"local Ollama"):
            MissionExecutor(self.tools).execute(parse_mission("What is Python?"),lambda:False,lambda *a:None)

    def test_multiple_tabs_each_get_a_native_launch(self):
        with patch("neuroos.missions.subprocess.run") as run:
            result=self.executor.execute(parse_mission("Open YouTube, GitHub and LinkedIn in Chrome"),lambda:False,lambda *a:None)
            self.assertEqual([c.args[0] for c in run.call_args_list],[
                ["/usr/bin/open","-b","com.google.Chrome",url] for url in
                ("https://www.youtube.com/","https://github.com/","https://www.linkedin.com/")])
            self.assertEqual(result["status"],"reported_done")
            self.assertEqual(len(result["outcomes"]),3)
            self.model.request.assert_not_called()

    def test_mixed_launches_and_partial_failure(self):
        from subprocess import CalledProcessError
        self.tools.open_app=Mock(side_effect=CalledProcessError(1,["open"]))
        self.tools.open_websites=Mock()
        result=self.executor.execute(parse_mission("Open Finder and YouTube and GitHub"),lambda:False,lambda *a:None)
        self.assertEqual(result["summary"],"2 of 3 launches accepted")
        self.assertEqual(result["outcomes"][0]["status"],"unconfirmed")
        self.tools.open_websites.assert_called_once()
        self.model.request.assert_not_called()

    def test_batch_validates_all_before_dispatch(self):
        mission=Mission("launch_batch",actions=(Mission("website","https://www.youtube.com/"), Mission("website","file:///tmp/test")))
        with patch("neuroos.missions.subprocess.run") as run, self.assertRaises(ValueError):
            self.executor.execute(mission,lambda:False,lambda *a:None)
        run.assert_not_called()

    def test_cancelled_batch_does_not_dispatch_remaining_targets(self):
        event=threading.Event()
        def first(*args):
            event.set()
            return {"name":"Finder","bundle":"com.apple.finder"}
        self.tools.open_app=Mock(side_effect=first)
        self.tools.open_websites=Mock()
        result=self.executor.execute(parse_mission("Open Finder and YouTube"),event.is_set,lambda *a:None)
        self.assertEqual(result["status"],"stopped")
        self.tools.open_websites.assert_not_called()

    def test_conversation_context_is_in_memory_and_cleared(self):
        ctrl=AutomaticController(":memory:",self.backend,self.model)
        try:
            ctrl.command("/api/start",{"goal":"Give my sister best wishes"})
            first=wait_finished(ctrl)
            self.assertEqual(first["intent"],"answer")
            self.assertEqual(first["conversation"][0]["reply"],"Wishing you happiness and success, dear sister!")
            ctrl.command("/api/start",{"goal":"Make it shorter"})
            second=wait_finished(ctrl)
            self.assertEqual(second["status"],"completed")
            self.assertEqual(len(second["conversation"]),2)
            messages=self.model.request.call_args.args[0]["messages"]
            self.assertIn({"role":"user","content":"Give my sister best wishes"},messages)
            self.assertEqual(self.backend.captures,0)
            ctrl.command("/api/reset",{})
            self.assertEqual(ctrl.state()["conversation"],[])
        finally:
            ctrl.close()

    def test_model_error_shows_result_card(self):
        ctrl=AutomaticController(":memory:",self.backend)
        try:
            ctrl.command("/api/start",{"goal":"What is an AI agent?"})
            state=wait_finished(ctrl)
            self.assertEqual(state["status"],"failed")
            self.assertIn("local Ollama",state["mission_result"]["detail"])
        finally:
            ctrl.close()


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

    def test_floki_address_routes_once_before_task_parsing(self):
        for text in ("Hey Floki, open YouTube", "Floki open Notes", "Hey Floki! Write a note: Floki rocks"):
            self.ctrl.command("/api/start",{"goal":text})
            self.assertEqual(wait_finished(self.ctrl)["status"],"completed")
        self.assertEqual(self.executor.calls,[Mission("website","https://www.youtube.com/"),
                                              Mission("open",app="notes"),Mission("draft","Floki rocks","textedit")])
        with self.assertRaisesRegex(ValueError,"Floki is ready"):
            self.ctrl.command("/api/start",{"goal":"Hey Floki!"})
        self.assertEqual(len(self.executor.calls),3)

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
        with self.assertRaisesRegex(ValueError, "mission changed"):
            self.ctrl.command("/api/stop",{"id":"old-job"})
        self.assertFalse(self.ctrl.cancel.is_set())
        self.ctrl.command("/api/stop",{"id":self.ctrl.state()["id"]})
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
