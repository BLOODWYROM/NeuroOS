import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, MagicMock
import urllib.error
from urllib.parse import urlsplit, parse_qs

from neuroos.agent_plan import validate_plan
from neuroos.automatic import AutomaticController
from neuroos.missions import MacTools, MissionExecutor, Cancelled
from neuroos.planners import LocalModelPlanner
from neuroos.portable import PortableBackend
from neuroos.whatsapp import WhatsApp, parse_command


NUMBER="+12025550123"
OTHER="+12025550124"
ENV={
    "NEUROOS_WHATSAPP_BUSINESS_SEND":"1",
    "NEUROOS_WHATSAPP_PHONE_ID":"12345678",
    "NEUROOS_WHATSAPP_API_VERSION":"v27.0",
    "NEUROOS_WHATSAPP_TOKEN":"fake-test-token",
    "NEUROOS_WHATSAPP_ALLOWED_NUMBERS":NUMBER,
}


def plan(tool,target,content):
    return {"summary":"Message task","steps":[{"tool":tool,"target":target,"content":content}],"remaining":[]}


def successful_api(opener):
    response=opener.open.return_value.__enter__.return_value
    response.read.return_value=json.dumps({"contacts":[{"wa_id":NUMBER[1:]}],"messages":[{"id":"wamid.fake"}]}).encode()


class WhatsAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"contacts.json"
        self.opener=MagicMock()
        self.service=WhatsApp(self.path,environment=ENV.copy(),opener=self.opener)

    def test_command_parser(self):
        self.assertEqual(parse_command("Save WhatsApp contact Riya: "+NUMBER),("contact_save","Riya",NUMBER))
        for goal in ("Send WhatsApp to Riya: Hello!", "Open WhatsApp and send a message to Riya saying Hello!", "Message Riya on WhatsApp saying Hello!"):
            self.assertEqual(parse_command(goal),("whatsapp_draft","Riya","Hello!"),goal)
        self.assertEqual(parse_command("Send business WhatsApp to Riya: Hello!")[0],"whatsapp_business_send")
        self.assertIsNone(parse_command("Send a message to Riya: WhatsApp?"))
        self.assertIsNone(parse_command("Open WhatsApp"))
        self.assertIsNone(parse_command("What is WhatsApp?"))

    def test_local_contact_book_never_guesses(self):
        self.service.save("Riya",NUMBER)
        self.assertEqual(WhatsApp(self.path).resolve("riya"),NUMBER)
        with self.assertRaises(ValueError): self.service.resolve("Ria")
        with self.assertRaises(ValueError): self.service.resolve("2025550123")
        with self.assertRaises(ValueError): self.service.save("RIYA",OTHER)
        self.service.forget("RIYA")
        self.assertEqual(self.service.contacts(),{})

    def test_draft_escapes_exact_message_and_never_sends(self):
        self.service.save("Riya",NUMBER)
        tools=Mock(spec=MacTools)
        body="Hi & how are you? 🎉\nSee you!"
        result=self.service.draft(tools,"Riya",body,lambda:False)
        url=tools.open_website.call_args.args[0]
        self.assertEqual(urlsplit(url).path,"/"+NUMBER[1:])
        self.assertEqual(parse_qs(urlsplit(url).query)["text"],[body])
        self.assertIn("No message has been sent",result["detail"])
        self.opener.open.assert_not_called()

    def test_generated_recipient_must_be_requested(self):
        self.service.save("Riya",NUMBER)
        self.service.save("Someone Else",OTHER)
        result=validate_plan(plan("whatsapp_draft","Riya","Happy birthday!"),"Wish Riya happy birthday on WhatsApp",self.service)
        self.assertEqual(result["steps"][0]["target"],NUMBER)
        with self.assertRaises(ValueError):
            validate_plan(plan("whatsapp_draft","Someone Else","Hi"),"Wish Riya happy birthday on WhatsApp",self.service)
        with self.assertRaises(ValueError):
            validate_plan(plan("whatsapp_draft","Riya","Hi"),"Write a note about Riya",self.service)
        self.service.forget("Riya")
        self.service.save("Riya",OTHER)
        with self.assertRaises(ValueError):
            validate_plan(result,"Wish Riya happy birthday on WhatsApp",self.service)

    def test_business_requires_exact_text_and_configured_number(self):
        self.service.save("Riya",NUMBER)
        goal="Send business WhatsApp to Riya: Exact text"
        result=validate_plan(plan("whatsapp_business_send","Riya","Exact text"),goal,self.service)
        self.assertEqual(result["steps"][0]["target"],NUMBER)
        with self.assertRaises(ValueError):
            validate_plan(plan("whatsapp_business_send","Riya","Changed"),goal,self.service)
        with self.assertRaises(ValueError):
            validate_plan(plan("whatsapp_business_send","Riya","Exact text"),"Send WhatsApp to Riya: Exact text",self.service)
        with self.assertRaises(ValueError):
            self.service.send_business(OTHER,"Hello",lambda:False)
        with self.assertRaises(ValueError):
            WhatsApp(self.path,environment={},opener=self.opener).send_business(NUMBER,"Hello",lambda:False)
        self.opener.open.assert_not_called()

    def test_business_api_dispatch_uses_fixed_https_and_no_retry(self):
        successful_api(self.opener)
        result=self.service.send_business(NUMBER,"Hi & thanks",lambda:False)
        req=self.opener.open.call_args.args[0]
        self.assertEqual(req.full_url,"https://graph.facebook.com/v27.0/12345678/messages")
        self.assertEqual(req.method,"POST")
        self.assertEqual(json.loads(req.data)["text"]["body"],"Hi & thanks")
        self.assertEqual(json.loads(req.data)["to"],NUMBER[1:])
        self.assertIn("not confirmed delivered",result["detail"])
        self.assertNotIn("fake-test-token",str(result))
        with self.assertRaises(ValueError): self.service.send_business(NUMBER,"Again",lambda:False)
        self.opener.open.assert_called_once()

    def test_unknown_outcome_and_cancellation(self):
        with self.assertRaises(Cancelled): self.service.send_business(NUMBER,"Hello",lambda:True)
        self.opener.open.assert_not_called()
        self.opener.open.side_effect=TimeoutError("private details")
        with self.assertRaisesRegex(RuntimeError,"unknown"):
            self.service.send_business(NUMBER,"Hello",lambda:False)
        self.opener.open.assert_called_once()

    def test_business_review_even_in_auto_plan_mode(self):
        self.service.save("Riya",NUMBER)
        successful_api(self.opener)
        executor=MissionExecutor(Mock(spec=MacTools),messaging=self.service)
        ctrl=AutomaticController(":memory:",PortableBackend("linux"),executor=executor,auto_plan=True)
        self.addCleanup(ctrl.close)
        ctrl.command("/api/start",{"goal":"Send business WhatsApp to Riya: Hello"})
        ctrl.worker.join(5)
        self.assertEqual(ctrl.state()["status"],"awaiting_approval")
        pending=ctrl.state()["pending_plan"]
        self.assertEqual(pending["plan"]["steps"][0]["target"],NUMBER)
        self.opener.open.assert_not_called()
        ctrl.command("/api/approve_plan",{"id":pending["id"],"allowed":True})
        ctrl.worker.join(5)
        self.opener.open.assert_called_once()
        self.assertEqual(ctrl.state()["status"],"reported_done")
        self.assertIn("Accepted by Meta",ctrl.state()["mission_result"]["text"])
        with self.assertRaises(ValueError): ctrl.command("/api/approve_plan",{"id":pending["id"],"allowed":True})

    def test_routine_auto_plan_runs_without_approval(self):
        tools=Mock(spec=MacTools)
        tools.open_app.return_value={"name":"Calendar","bundle":"com.apple.iCal"}
        model=LocalModelPlanner("fake")
        model.request=Mock(return_value={"message":{"content":json.dumps(plan("open_app","Calendar",""))}})
        ctrl=AutomaticController(":memory:",PortableBackend("linux"),model,executor=MissionExecutor(tools,model,messaging=self.service),auto_plan=True)
        self.addCleanup(ctrl.close)
        ctrl.command("/api/start",{"goal":"Agent: open Calendar"})
        ctrl.worker.join(5)
        self.assertIsNone(ctrl.state()["pending_plan"])
        tools.open_app.assert_called_once()

    def test_generated_message_review_and_decline(self):
        self.service.save("Riya",NUMBER)
        tools=Mock(spec=MacTools)
        model=LocalModelPlanner("fake")
        model.request=Mock(return_value={"message":{"content":json.dumps(plan("whatsapp_draft","Riya","Happy birthday!"))}})
        ctrl=AutomaticController(":memory:",PortableBackend("linux"),model,executor=MissionExecutor(tools,model,messaging=self.service),auto_plan=True)
        self.addCleanup(ctrl.close)
        ctrl.command("/api/start",{"goal":"Write a birthday wish to Riya on WhatsApp"})
        ctrl.worker.join(5)
        pending=ctrl.state()["pending_plan"]
        self.assertEqual(ctrl.state()["status"],"awaiting_approval")
        ctrl.command("/api/approve_plan",{"id":pending["id"],"allowed":False})
        tools.open_website.assert_not_called()
        self.opener.open.assert_not_called()


    def test_explicit_opt_in_allows_verbatim_business_send_without_extra_review(self):
        self.service.env["NEUROOS_WHATSAPP_AUTO_SEND"]="1"
        self.service.save("Riya",NUMBER)
        successful_api(self.opener)
        ctrl=AutomaticController(":memory:",PortableBackend("linux"),
            executor=MissionExecutor(Mock(spec=MacTools),messaging=self.service),auto_plan=True)
        self.addCleanup(ctrl.close)
        ctrl.command("/api/start",{"goal":"Send business WhatsApp to Riya: Hello"})
        ctrl.worker.join(5)
        self.assertIsNone(ctrl.state()["pending_plan"])
        self.opener.open.assert_called_once()
        self.assertEqual(ctrl.state()["status"],"reported_done")
