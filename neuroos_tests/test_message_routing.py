"""Natural voice messaging routes; tests never touch a real account."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from neuroos.automatic import AutomaticController
from neuroos.missions import MacTools, MissionExecutor
from neuroos.personal_whatsapp import explicit_send, dispatch_chat, _phone_lines
from neuroos.portable import PortableBackend
from neuroos.whatsapp import WhatsApp, parse_command, generated_send_request
from neuroos_tests.test_personal_whatsapp import FakeChat, NUMBER, OTHER


class MessageRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.messaging=WhatsApp(Path(self.tmp.name)/"contacts.json")
        self.sender=Mock()
        self.sender.send.return_value={"summary":"Outgoing message observed","status":"completed","app":"WhatsApp Web"}
        self.model=Mock(model="mock")
        self.executor=MissionExecutor(Mock(spec=MacTools),self.model,messaging=self.messaging)

    def controller(self,enabled=True):
        ctrl=AutomaticController(":memory:",PortableBackend("linux"),self.model,executor=self.executor,personal_whatsapp=enabled,personal_sender=self.sender,auto_plan=True,native_agent=True)
        self.addCleanup(ctrl.close)
        return ctrl

    def test_exact_natural_voice_sends(self):
        for goal in (
            "Open WhatsApp, send a message to Riya saying Hi!",
            "Hey NeuroOS, can you open WhatsApp and send Riya a message saying Hi!",
            "Open WhatsApp and send message to Riya that Hi!",
            "Tell Riya on WhatsApp that Hi!",
            "Send a message to Riya on WhatsApp saying Hi!",
            "Message Riya on WhatsApp saying Hi!",
            "Open WhatsApp and message Riya: Hi!",
            "Send \"Hi!\" to Riya on WhatsApp",
            "Open WhatsApp and send \"Hi!\" to Riya",
            "Open Whats App and send a message to Riya saying, Hi!",
            "Send WhatsApp to \"Riya\": Hi!",
        ):
            with self.subTest(goal=goal):
                self.assertEqual(parse_command(goal),("whatsapp_draft","Riya","Hi!"))
                self.assertTrue(explicit_send(goal))
        self.assertFalse(explicit_send("Write a WhatsApp message to Riya saying Hi!"))
        self.assertFalse(explicit_send("How do I send WhatsApp messages?"))

    def test_greetings_are_literal_and_addressed(self):
        for goal,body in (
            ("Say hi to Riya on WhatsApp","hi"),
            ("Hey Neuro, please say hello to Riya on Whats App.","hello"),
            ("Open WhatsApp and say good morning to Riya","good morning"),
            ("Can you say hey to Riya via WhatsApp?","hey"),
            ("Send hi to Riya on WhatsApp","hi"),
            ("Message Riya hello on WhatsApp","hello"),
            ('Say “I am going to class, then open Notes” to Riya on WhatsApp','I am going to class, then open Notes'),
        ):
            with self.subTest(goal=goal):
                self.assertTrue(explicit_send(goal))
                self.assertEqual(parse_command(goal),("whatsapp_draft","Riya",body))

    def test_greeting_goes_to_personal_sender_once(self):
        ctrl=self.controller()
        ctrl.command("/api/start",{"goal":"Say hi to Riya on WhatsApp"})
        ctrl.worker.join(5)
        self.assertEqual(ctrl.state()["status"],"completed")
        self.assertEqual(ctrl.state()["intent"],"task")
        self.sender.send.assert_called_once()
        self.assertEqual(self.sender.send.call_args.args[:2],("Riya","hi"))
        self.model.request.assert_not_called()

    def test_preview_never_launches_or_sends(self):
        self.messaging.save("Riya",NUMBER)
        ctrl=self.controller()
        ctrl.command("/api/start",{"goal":"Preview message: Say hi to Riya on WhatsApp"})
        ctrl.worker.join(5)
        result=ctrl.state()["mission_result"]
        self.assertEqual(result["text"],"To: "+NUMBER+"\nMessage: hi")
        self.assertIn("Nothing sent",result["summary"])
        self.sender.send.assert_not_called()
        self.model.request.assert_not_called()

    def test_unlinked_or_incomplete_say_is_actionable(self):
        ctrl=self.controller(False)
        for goal in ("Say hi to Riya on WhatsApp", "Say hi on WhatsApp", "Say something to Riya on WhatsApp"):
            ctrl.command("/api/start",{"goal":goal})
            ctrl.worker.join(5)
            self.assertEqual(ctrl.state()["status"],"failed")
            self.assertIn("--personal-whatsapp",ctrl.state()["mission_result"]["detail"])
        self.sender.send.assert_not_called()
        self.model.request.assert_not_called()

    def test_ambiguous_greeting_and_questions_never_send(self):
        for goal in ("Say hi to Riya", "How do I say hi to Riya on WhatsApp?",
                     "Do not say hi to Riya on WhatsApp", "Write a note: Say hi to Riya on WhatsApp",
                     "Say hi to Riya on WhatsApp but don't send it", "Say how to send a greeting on WhatsApp"):
            self.assertFalse(explicit_send(goal),goal)
        ctrl=self.controller()
        for goal in ("Say hi to Riya and Alex on WhatsApp","Say hi to everyone on WhatsApp"):
            with self.assertRaises(ValueError):
                ctrl.command("/api/start",{"goal":goal})
        self.sender.send.assert_not_called()
        self.model.request.assert_not_called()

    def test_automatic_sender_uses_unknown_name_not_chat_model(self):
        ctrl=self.controller()
        ctrl.command("/api/start",{"goal":"Open WhatsApp, send a message to Riya saying Hi!"})
        ctrl.worker.join(5)
        self.assertEqual(ctrl.state()["status"],"completed")
        self.assertIsNone(ctrl.state()["pending_plan"])
        self.assertEqual(self.sender.send.call_args.args[:2],("Riya","Hi!"))
        self.model.request.assert_not_called()

    def test_local_alias_preferred_and_number_format(self):
        self.messaging.save("Riya",NUMBER)
        ctrl=self.controller()
        ctrl.command("/api/start",{"goal":"Tell Riya on WhatsApp that I will be there"})
        ctrl.worker.join(5)
        self.assertEqual(self.sender.send.call_args.args[:2],(NUMBER,"I will be there"))
        self.assertEqual(parse_command("Send WhatsApp to +1 202 555 0123: Hello")[1],NUMBER)
        for target in ("someone","him","2025550123","everyone"):
            with self.assertRaises(ValueError):
                self.messaging.resolve_personal(target)

    def test_missing_body_is_actionable_not_chat(self):
        ctrl=self.controller()
        ctrl.command("/api/start",{"goal":"Open WhatsApp and send a message to Riya"})
        ctrl.worker.join(5)
        result=ctrl.state()["mission_result"]
        self.assertEqual(result["status"],"failed")
        self.assertIn("exact text",result["detail"])
        self.sender.send.assert_not_called()
        self.model.request.assert_not_called()

    def test_disabled_sender_reports_required_setup(self):
        ctrl=self.controller(False)
        ctrl.command("/api/start",{"goal":"Send WhatsApp to Riya: Hello"})
        ctrl.worker.join(5)
        self.assertIn("--personal-whatsapp",ctrl.state()["mission_result"]["detail"])
        self.sender.send.assert_not_called()
        self.model.request.assert_not_called()

    def test_generated_message_review_then_actual_send(self):
        ctrl=self.controller()
        self.executor.generate=Mock(return_value="Happy birthday, Riya! Have a lovely day.")
        cmd="Open WhatsApp and send a birthday message to Riya"
        self.assertEqual(generated_send_request(cmd)[0],"Riya")
        ctrl.command("/api/start",{"goal":cmd})
        ctrl.worker.join(5)
        pending=ctrl.state()["pending_plan"]
        self.assertEqual(ctrl.state()["status"],"awaiting_approval")
        self.assertEqual(pending["purpose"],"personal_send")
        self.sender.send.assert_not_called()
        ctrl.command("/api/approve_plan",{"id":pending["id"],"allowed":True})
        ctrl.worker.join(5)
        self.assertEqual(self.sender.send.call_args.args[:2],("Riya","Happy birthday, Riya! Have a lovely day."))

    def test_generated_message_decline_does_not_send(self):
        ctrl=self.controller()
        self.executor.generate=Mock(return_value="Happy birthday!")
        ctrl.command("/api/start",{"goal":"Send a birthday wish to Riya on WhatsApp"})
        ctrl.worker.join(5)
        pending=ctrl.state()["pending_plan"]
        ctrl.command("/api/approve_plan",{"id":pending["id"],"allowed":False})
        self.sender.send.assert_not_called()

    def test_name_dispatch_reports_verified_number_not_alias(self):
        class NamedChat(FakeChat):
            def open(self,target,cancelled):
                self.number=NUMBER
        result=dispatch_chat(NamedChat(),"Riya","Hi",lambda:False,lambda *a:None)
        self.assertIn(NUMBER,result["text"])
        self.assertEqual(result["status"],"completed")
        self.assertEqual(_phone_lines("Contact info\n+1 (202) 555-0123\n+1 202 555 0124"),{NUMBER,OTHER})


if __name__=="__main__":
    unittest.main()
