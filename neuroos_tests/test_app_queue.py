"""Offline integration tests. Never requests a real account or runs a Mac shortcut."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from neuroos.app_actions import AppActions
from neuroos.automatic import AutomaticController
from neuroos.missions import MacTools, MissionExecutor
from neuroos.multi_agent import route_request
from neuroos.native_agent import MacAX, explicit_controls, run_agent, run_controls
from neuroos.social import SocialSender, thread_url
from neuroos.whatsapp import WhatsApp
from neuroos_tests.test_automatic import FakeDesktop
from neuroos_tests.test_native_agent import FRONT, FakeAX, action

UID = "12345678-7812-abcd-1234-1234567890ab"
IG = "https://www.instagram.com/direct/t/1234567890/"
SNAP = "https://www.snapchat.com/web/abcdef12345-67890"
SUCCESS = {"status": "completed", "summary": "Outgoing message observed"}
QUEUE = (
    'Open WhatsApp and send a message to Riya saying "Hi, then open Notes" '
    "then open Instagram and message Jay saying Hi there, "
    "then open Snapchat and send a message to Dev saying Hello"
)


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = AppActions(self.root / "actions.json")
        self.social = SocialSender(self.root)
        self.social._save(
            {
                "instagram": {"jay": dict(url=IG, title="Jay", alias="Jay")},
                "snapchat": {"dev": dict(url=SNAP, title="Dev", alias="Dev")},
            }
        )
        self.calls = []
        self.wa = Mock()
        self.wa.send.side_effect = lambda to, body, *a: (
            self.calls.append(("whatsapp", to, body)) or SUCCESS
        )
        self.social.send = Mock(
            side_effect=lambda app, to, body, *a, **kw: self.calls.append((app, to, body)) or SUCCESS
        )
        backend = FakeDesktop()
        self.tools = MacTools(backend)
        self.tools.open_website = Mock()
        self.executor = MissionExecutor(self.tools, messaging=WhatsApp(self.root / "contacts"))
        self.ctrl = AutomaticController(
            ":memory:",
            backend,
            executor=self.executor,
            auto_plan=True,
            native_agent=True,
            personal_whatsapp=True,
            personal_sender=self.wa,
            social_sender=self.social,
        )
        self.ctrl.app_actions = self.app
        self.addCleanup(self.ctrl.close)

    def execute(self, goal):
        self.ctrl.command("/api/start", dict(goal=goal))
        self.ctrl.worker.join(4)
        self.assertFalse(self.ctrl.worker.is_alive())
        return self.ctrl.state()["mission_result"]

    def test_spoken_greetings_and_launch(self):
        self.execute("Say hi to Riya on WhatsApp then say hello to Jay on Instagram and say hey to Dev on Snapchat then open YouTube")
        self.assertEqual(self.calls,[("whatsapp","Riya","hi"),("instagram","Jay","hello"),("snapchat","Dev","hey")])
        self.tools.open_website.assert_called_once()

    def test_bad_second_greeting_blocks_first(self):
        with self.assertRaises(ValueError):
            self.execute("Say hi to Riya on WhatsApp then say hello to Unknown on Instagram")
        self.assertFalse(self.calls)

    def test_mixed_queue(self):
        result = self.execute(QUEUE + " then open Amazon and find shirts")
        self.assertEqual(
            self.calls,
            [
                ("whatsapp", "Riya", "Hi, then open Notes"),
                ("instagram", "Jay", "Hi there"),
                ("snapchat", "Dev", "Hello"),
            ],
        )
        self.tools.open_website.assert_called_once()
        self.assertEqual(len(result["outcomes"]), 4)
        self.assertIsNone(self.ctrl.pending_plan)

    def test_one_utterance(self):
        result = self.execute(
            "open WhatsApp and send message to Riya saying hi and open Instagram and send Jay a message saying hey and open Snapchat and message Dev saying hi"
        )
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(result["status"], "completed")

    def test_explicit_one_chat(self):
        self.execute('Send "Hello" to @Jay on Instagram')
        self.assertEqual(self.calls, [("instagram", "Jay", "Hello")])

    def test_preflight_rejects_whole_queue(self):
        for suffix in (
            "then open Instagram and message Unknown saying Hi",
            "then open Snapchat and message Dev",
            "then open Snapchat and message Dev saying Hello",
            "then open Telegram and send a message to someone",
            "then open WhatsApp and send message to him saying test",
            'then open Instagram and message Jay saying "oops',
        ):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                self.execute(QUEUE + " " + suffix)
        self.assertFalse(self.calls)

    def test_no_message_from_note_or_question(self):
        with patch.object(self.executor, "execute", return_value=SUCCESS):
            self.execute("Write a note: Open Instagram and message Jay saying hello")
            self.execute("How do I open Snapchat and message Dev saying hello?")
        self.assertFalse(self.calls)

    def test_independent_send_after_uncertain(self):
        self.wa.send.side_effect = None
        self.wa.send.return_value = {"status": "reported_done", "summary": "unknown"}
        result = self.execute(QUEUE)
        self.wa.send.assert_called_once()
        self.assertEqual(
            [o["status"] for o in result["outcomes"]], ["unconfirmed", "completed", "completed"]
        )
        self.assertIn("2 of 3", result["summary"])

    def test_cancel_remaining(self):
        self.wa.send.side_effect = lambda *a: self.ctrl.cancel.set() or SUCCESS
        result = self.execute(QUEUE)
        self.social.send.assert_not_called()
        self.assertEqual(result["status"], "stopped")

    def test_shortcut_in_queue_passes_exact_input(self):
        with (
            patch("neuroos.app_actions._installed", return_value=[("Chat test", UID)]),
            patch(
                "neuroos.app_actions.subprocess.run", return_value=subprocess.CompletedProcess([], 0)
            ) as run,
        ):
            self.app.link("Chat App", "message Pat", "Chat test")
            result = self.execute(
                'Open Chat App and send a message to Pat saying "Hello & $home" then open Instagram and message Jay saying Hi'
            )
            self.assertEqual(len(result["outcomes"]), 2)
            run.assert_called_once()
            self.assertEqual(
                run.call_args.args[0], ["/usr/bin/shortcuts", "run", UID, "--input-path", "-"]
            )
            self.assertEqual(run.call_args.kwargs["input"], b"Hello & $home")
            self.app.link("Chat App", "message Pat")
            self.assertFalse(self.app.load())

    def test_ordinary_shortcut_and_stale_link(self):
        with (
            patch("neuroos.app_actions._installed", return_value=[("Work", UID)]),
            patch(
                "neuroos.app_actions.subprocess.run", return_value=subprocess.CompletedProcess([], 0)
            ) as run,
        ):
            self.app.link("Things", "capture task", "Work")
            self.execute("Open Things and capture task saying finish homework then open YouTube")
            self.assertEqual(run.call_args.kwargs["input"], b"finish homework")
            self.tools.open_website.assert_called_once()
            with patch("neuroos.app_actions._installed", return_value=[]):
                self.assertEqual(
                    self.execute("Open Things and capture task saying test")["status"], "failed"
                )
            run.assert_called_once()

    def test_chat_binding_changed(self):
        sender = SocialSender(self.root, session=Mock())
        with self.assertRaisesRegex(ValueError, "changed"):
            sender.send("instagram", "Jay", "Hi", lambda: False, Mock(), binding=(IG, "Someone else"))
        sender.session.assert_not_called()

    def test_only_supported_thread_urls(self):
        for url in (
            IG + "?redirect=bad",
            IG + "#inbox",
            "https://www.instagram.com.evil.com/direct/t/1234/",
            "https://www.instagram.com/direct/inbox/",
            "https://web.snapchat.com/",
        ):
            with self.assertRaises(ValueError):
                thread_url("instagram", url)

    def test_app_control_and_handoff(self):
        mission = route_request(
            'Open Example Editor, then click "New Note" then type "Hello" into "Note body" then open Preview and zoom in',
            native_agent=True,
            auto_plan=True,
        )
        self.assertEqual([a.app for a in mission.actions], ["Example Editor", "Preview"])
        backend = Mock()
        backend.frontmost.return_value = FRONT
        api = FakeAX()
        driver = MacAX(backend, FRONT, lambda: False, api)
        with patch("neuroos.native_agent.time.sleep"):
            result = run_controls(
                driver, explicit_controls(mission.actions[0].content), lambda: False, Mock()
            )
        self.assertEqual(result["action_count"], 2)
        self.assertEqual(api.calls, [("press", "new"), ("set", "editor", "Hello")])
        self.assertEqual(
            route_request("Show controls in Example Editor", native_agent=True, auto_plan=True).app,
            "Example Editor",
        )
        self.assertEqual(
            route_request("Open Notes and Zoom", native_agent=True, auto_plan=True).kind, "launch_batch"
        )

    def test_mixed_native_and_direct_message(self):
        with patch("neuroos.automatic.execute_native", return_value=SUCCESS) as native:
            result = self.execute(
                'Open Notes and create a note then write "Test" then open Instagram and message Jay saying "Hello"'
            )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(native.call_args.args[1:3], ("Notes", 'create a note then write "Test"'))
        self.assertEqual(self.calls, [("instagram", "Jay", "Hello")])

    def test_explicit_handoffs_with_unlisted_verbs(self):
        plan = route_request(
            "In Example Editor: adjust the brightness then in Preview: zoom in",
            native_agent=True,
            auto_plan=True,
        )
        self.assertEqual([step.app for step in plan.actions], ["Example Editor", "Preview"])
        self.assertEqual(plan.actions[0].content, "adjust the brightness")

    def test_no_false_finish(self):
        driver = Mock(front=FRONT)
        driver.snapshot.return_value = []
        model = Mock(model="fake")
        model.request.return_value = {"message": {"content": json.dumps(action("finish"))}}
        with self.assertRaisesRegex(RuntimeError, "Only the app opened"):
            run_agent(driver, model, "create a note", lambda: False, Mock())
        driver.perform.assert_not_called()
