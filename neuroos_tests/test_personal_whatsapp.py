from contextlib import nullcontext
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from neuroos.cli import main
from neuroos.personal_whatsapp import BeforeSendError, WEB, _wait_for_search, dispatch_chat, explicit_send, WebChat, _same_phone
from neuroos.whatsapp import WhatsApp
from neuroos.social import dispatch

IG="https://www.instagram.com/direct/t/1234567890/"
SNAP="https://www.snapchat.com/web/abcdef12345-67890"
from neuroos.automatic import AutomaticController
from neuroos.missions import Cancelled, MacTools, MissionExecutor
from neuroos.portable import PortableBackend

NUMBER="+12025550123"  # Reserved illustrative US number, never contacted.
OTHER="+12025550124"

class FakeChat:
    def __init__(self,original=""):
        self.value=original
        self.sent=0
        self.count=0
        self.verified=0

    def open(self,number,cancelled): self.number=number
    def verify_recipient(self): self.verified+=1
    def body(self): return self.value
    def fill(self,body): self.value=body
    def outgoing_count(self,body): return self.count
    def send_once(self,body,cancelled):
        self.sent+=1
        self.value=""
        self.count+=1


class PersonalTests(unittest.TestCase):
    def test_requires_explicit_send(self):
        self.assertTrue(explicit_send("Open WhatsApp and send a message to Riya saying Hi!"))
        self.assertTrue(explicit_send("Send WhatsApp to Riya: Hi!"))
        self.assertFalse(explicit_send("Write WhatsApp message to Riya: Hi!"))
        self.assertFalse(explicit_send("Draft WhatsApp message to Riya: Hi!"))

    def test_exact_phone_format(self):
        self.assertTrue(_same_phone("Contact info\n+1 (202) 555-0123",NUMBER))
        self.assertFalse(_same_phone("Contact info\n+1 (202) 555-0124",NUMBER))
        self.assertFalse(_same_phone("I am +12025550123",NUMBER))

    def test_one_send_and_outgoing_evidence(self):
        chat=FakeChat()
        result=dispatch_chat(chat,NUMBER,"Hello",lambda:False,lambda *a:None)
        self.assertEqual(result["status"],"completed")
        self.assertEqual(chat.sent,1)
        self.assertGreaterEqual(chat.verified,2)

    def test_existing_draft_not_overwritten(self):
        chat=FakeChat("Unsent content")
        with self.assertRaisesRegex(RuntimeError,"existing WhatsApp draft"):
            dispatch_chat(chat,NUMBER,"Hello",lambda:False,lambda *a:None)
        self.assertEqual(chat.value,"Unsent content")
        self.assertEqual(chat.sent,0)

    def test_unverified_recipient_and_cancel_never_send(self):
        chat=FakeChat()
        chat.verify_recipient=Mock(side_effect=RuntimeError("Wrong chat"))
        with self.assertRaises(RuntimeError):
            dispatch_chat(chat,NUMBER,"Hello",lambda:False,lambda *a:None)
        self.assertEqual(chat.sent,0)
        with self.assertRaises(Cancelled):
            dispatch_chat(chat,NUMBER,"Hello",lambda:True,lambda *a:None)

    def test_unknown_result_never_retries(self):
        chat=FakeChat()
        chat.send_once=Mock(side_effect=TimeoutError())
        result=dispatch_chat(chat,NUMBER,"Hello",lambda:False,lambda *a:None)
        self.assertEqual(result["status"],"reported_done")
        self.assertIn("unknown",result["summary"])
        chat.send_once.assert_called_once()

    def test_controller_explicit_opt_in_personal_send_no_second_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            messaging=WhatsApp(Path(d)/"contacts.json")
            messaging.save("Riya",NUMBER)
            sender=Mock()
            sender.send.return_value={"summary":"Observed outgoing","status":"completed","app":"WhatsApp Web"}
            tools=Mock(spec=MacTools)
            ctrl=AutomaticController(":memory:",PortableBackend("linux"),executor=MissionExecutor(tools,messaging=messaging),personal_whatsapp=True,personal_sender=sender)
            self.addCleanup(ctrl.close)
            ctrl.command("/api/start",{"goal":"Send WhatsApp to Riya: Hello"})
            ctrl.worker.join(5)
            self.assertEqual(ctrl.state()["status"],"completed")
            self.assertIsNone(ctrl.state()["pending_plan"])
            self.assertEqual(sender.send.call_args.args[:2],(NUMBER,"Hello"))
            sender.send.reset_mock()
            ctrl.command("/api/start",{"goal":"Write WhatsApp message to Riya: Don't send"})
            ctrl.worker.join(5)
            sender.send.assert_not_called()
            tools.open_website.assert_called_once()

    def test_controller_search_failure_is_before_send(self):
        sender=Mock()
        sender.send.side_effect=BeforeSendError("Chat search unavailable")
        with tempfile.TemporaryDirectory() as folder:
            executor=MissionExecutor(Mock(spec=MacTools),messaging=WhatsApp(Path(folder)/"contacts"))
            ctrl=AutomaticController(":memory:",PortableBackend("linux"),executor=executor,
                                     personal_whatsapp=True,personal_sender=sender)
            self.addCleanup(ctrl.close)
            ctrl.command("/api/start",{"goal":"say hi to riya on whatsapp"})
            ctrl.worker.join(5)
            self.assertEqual(ctrl.state()["status"],"failed")
            self.assertIn("No message sent",ctrl.state()["mission_result"]["summary"])
            self.assertEqual(ctrl.state()["mission_result"]["detail"],"Chat search unavailable")
            sender.send.assert_called_once()

    def test_controller_routes_native_task_without_approval(self):
        model=Mock()
        executor=MissionExecutor(Mock(spec=MacTools),model)
        ctrl=AutomaticController(":memory:",PortableBackend("linux"),model,executor=executor,native_agent=True)
        self.addCleanup(ctrl.close)
        with patch("neuroos.automatic.execute_native",return_value={"summary":"Done","status":"reported_done","app":"Notes"}) as execute:
            ctrl.command("/api/start",{"goal":"Control Notes: create a note"})
            ctrl.worker.join(5)
            self.assertEqual(execute.call_args.args[1:3],("Notes","create a note"))
            self.assertIsNone(ctrl.state()["pending_plan"])


# Local fixture only: route interception prevents any network requests or
# real WhatsApp accounts from being opened during these UI tests.
@unittest.skipUnless(importlib.util.find_spec("playwright"),"Optional Chromium fixture test")
class WebFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.playwright=sync_playwright().start()
        try:
            bundled=Path(cls.playwright.chromium.executable_path)
            executable=str(bundled) if bundled.is_file() else shutil.which("chromium")
            cls.browser=cls.playwright.chromium.launch(executable_path=executable,headless=True)
        except Exception as exc:
            cls.playwright.stop()
            if os.environ.get("NEUROOS_REQUIRE_BROWSER_TESTS")=="1":
                raise RuntimeError("Required Chromium fixture could not launch") from exc
            raise unittest.SkipTest("Chromium could not launch")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def page(self,number=NUMBER,heading="Contact info",header="Riya"):
        page=self.browser.new_page()
        self.addCleanup(page.close)
        html=f"""<!doctype html><html><body>
<div id="main"><header onclick="document.querySelector('aside').hidden=false">{header}</header>
<div id="chat"></div><footer><div contenteditable="true" role="textbox"></div>
<button aria-label="Send" onclick="const field=document.querySelector('[contenteditable]'); const msg=document.createElement('div'); msg.className='message-out'; msg.textContent=field.innerText; document.getElementById('chat').appendChild(msg); field.innerText='';">Send</button></footer></div>
<aside hidden data-testid="contact-info-drawer"><header>{heading}</header><p>{number}</p></aside></body></html>"""
        page.route("**/*",lambda route:route.fulfill(status=200,content_type="text/html",body=html))
        return page

    def named_page(self,*,duplicate=False,heading="Contact info",search='<div contenteditable="true" role="textbox"></div>'):
        page=self.browser.new_page()
        self.addCleanup(page.close)
        second='<span title="Riya">Riya</span>' if duplicate else ""
        html=f"""<!doctype html><html><body>
<div id="side">{search}<div id="pane-side">
<span title="Riya Patel">Riya Patel</span>
<span title="Riya" onclick="document.querySelector('#main').hidden=false">Riya</span>{second}
</div></div>
<div id="main" hidden><header onclick="document.querySelector('aside').hidden=false">Riya</header>
<div id="chat"></div><footer><div contenteditable="true" role="textbox"></div>
<button aria-label="Send" onclick="const field=document.querySelector('#main footer [contenteditable]'); const msg=document.createElement('div'); msg.className='message-out'; msg.textContent=field.innerText; document.getElementById('chat').appendChild(msg); field.innerText='';">Send</button></footer></div>
<aside hidden data-testid="contact-info-drawer"><header>{heading}</header><p>{NUMBER}</p></aside></body></html>"""
        page.route("**/*",lambda route:route.fulfill(status=200,content_type="text/html",body=html))
        return page

    def test_alternate_search_layout_check_does_not_send(self):
        page=self.named_page(search='<input type="text" placeholder="Search or start a new chat">')
        with patch("neuroos.personal_whatsapp.browser_session",return_value=nullcontext(page)), \
                patch.object(WhatsApp,"resolve_personal",return_value="Riya"), patch("builtins.print") as info:
            self.assertEqual(main(["whatsapp-check","Riya"]),0)
        self.assertIn(NUMBER[-4:],info.call_args.args[0])
        self.assertNotIn(NUMBER,info.call_args.args[0])
        self.assertEqual(page.locator("#side input").input_value(),"Riya")
        self.assertEqual(page.locator("#main footer [contenteditable]").inner_text(),"")
        self.assertEqual(page.locator(".message-out").count(),0)

    def test_check_saved_alias_skips_search(self):
        page=self.page()
        with tempfile.TemporaryDirectory() as folder:
            book=WhatsApp(Path(folder)/"contacts")
            book.save("Riya",NUMBER)
            with patch("neuroos.personal_whatsapp.browser_session",return_value=nullcontext(page)), \
                    patch("neuroos.whatsapp.WhatsApp",return_value=book), patch("builtins.print"), \
                    patch.object(WebChat,"_search_name") as search:
                self.assertEqual(main(["whatsapp-check","riya"]),0)
                search.assert_not_called()
        self.assertIn("phone="+NUMBER[1:],page.url)
        self.assertEqual(page.locator(".message-out").count(),0)
        self.assertEqual(page.locator("footer [contenteditable]").inner_text(),"")

    def test_legacy_search_and_visible_composer(self):
        page=self.named_page(search='<div data-tab="3" contenteditable="true"></div>')
        page.goto(WEB)
        page.locator("#main").evaluate("el => el.hidden=false")
        field=_wait_for_search(page,lambda:False,timeout=0)
        self.assertEqual(field.get_attribute("data-tab"),"3")
        self.assertEqual(page.locator("footer [contenteditable]").inner_text(),"")

    def test_collapsed_search(self):
        page=self.named_page(search='<button aria-label="Search" onclick="this.nextElementSibling.hidden=false">Search</button>'
                                   '<input aria-label="Search chats" hidden>')
        with patch("neuroos.personal_whatsapp.browser_session",return_value=nullcontext(page)), patch("builtins.print"):
            self.assertEqual(main(["whatsapp-check"]),0)
        self.assertTrue(page.locator("#side input").is_visible())
        self.assertEqual(page.locator("#side input").input_value(),"")
        self.assertFalse(page.locator("#main").is_visible())

    def test_distinguish_login_loading_missing_and_ambiguous_search(self):
        page=self.named_page()
        page.goto(WEB)
        cases=[
            ('<canvas aria-label="Scan QR code"></canvas>',"shows a login code"),
            ('<div>loading</div>',"did not finish loading"),
            ('<div id="side">Chats<input aria-label="Search messages"></div>'
             '<div id="main"><input type="search" aria-label="Search chats"></div>'
             '<footer><div contenteditable="true" aria-label="Search or start a new chat"></div></footer>',"search field was unavailable"),
            ('<div id="side"><input type="search"><input type="search"></div>',"Multiple chat search"),
        ]
        for markup,expected in cases:
            with self.subTest(expected=expected):
                page.set_content(markup)
                with self.assertRaisesRegex(BeforeSendError,expected):
                    _wait_for_search(page,lambda:False,timeout=0)
        with self.assertRaises(Cancelled):
            _wait_for_search(page,lambda:True,timeout=0)

    def test_dom_fixture_name_search_then_verified_send(self):
        page=self.named_page()
        result=dispatch_chat(WebChat(page),"Riya","Hello from name search",lambda:False,lambda *a:None)
        self.assertEqual(result["status"],"completed")
        self.assertIn(NUMBER,result["text"])
        self.assertEqual(page.locator(".message-out").count(),1)

    def test_spoken_greeting_to_outgoing_bubble(self):
        # Playwright stays on its creating thread. Dispatch the controller's
        # resolved arguments against the isolated browser after the worker ends.
        with tempfile.TemporaryDirectory() as folder:
            sender=Mock()
            sender.send.return_value={"status":"reported_done","summary":"Captured for fixture"}
            model=Mock()
            executor=MissionExecutor(Mock(spec=MacTools),model,messaging=WhatsApp(Path(folder)/"contacts"))
            ctrl=AutomaticController(":memory:",PortableBackend("linux"),model,executor=executor,
                                     personal_whatsapp=True,personal_sender=sender)
            try:
                ctrl.command("/api/start",{"goal":"Say hi to Riya on WhatsApp"})
                ctrl.worker.join(4)
                sender.send.assert_called_once()
                model.request.assert_not_called()
                target,body=sender.send.call_args.args[:2]
                page=self.named_page()
                result=dispatch_chat(WebChat(page),target,body,lambda:False,Mock())
                self.assertEqual(result["status"],"completed")
                self.assertEqual(page.locator(".message-out").all_text_contents(),["hi"])
            finally:
                ctrl.close()

    def test_dom_fixture_duplicate_names_never_send(self):
        page=self.named_page(duplicate=True)
        with self.assertRaisesRegex(RuntimeError,"More than one exact"):
            dispatch_chat(WebChat(page),"Riya","Hello",lambda:False,lambda *a:None)
        self.assertEqual(page.locator(".message-out").count(),0)

    def test_dom_fixture_group_name_never_send(self):
        page=self.named_page(heading="Group info")
        with self.assertRaises(RuntimeError):
            dispatch_chat(WebChat(page),"Riya","Hello",lambda:False,lambda *a:None)
        self.assertEqual(page.locator(".message-out").count(),0)

    def test_dom_fixture_send_and_exact_text(self):
        page=self.page()
        result=dispatch_chat(WebChat(page),NUMBER,"Hi & welcome! 🎉",lambda:False,lambda *a:None)
        self.assertEqual(result["status"],"completed")
        self.assertEqual(page.locator(".message-out").count(),1)
        self.assertEqual(page.locator(".message-out").inner_text(),"Hi & welcome! 🎉")

    def test_dom_fixture_wrong_recipient_even_with_phone_group_title(self):
        page=self.page(number=OTHER,heading="Group info",header=NUMBER)
        with self.assertRaises(RuntimeError):
            dispatch_chat(WebChat(page),NUMBER,"Hello",lambda:False,lambda *a:None)
        self.assertEqual(page.locator(".message-out").count(),0)

    def social_page(self,original=""):
        page=self.browser.new_page()
        self.addCleanup(page.close)
        html="""<header><h2>Jay</h2></header><section></section>
        <div role="textbox" contenteditable="true">"""+original+"""</div>
        <script>
        const editor=document.querySelector('[role=textbox]');
        editor.onkeydown=e=>{
          if(e.key==='Enter'){
            e.preventDefault();
            const row=document.createElement('div');
            row.setAttribute('aria-label','You sent');
            row.textContent=editor.innerText;
            editor.innerText='';
            document.querySelector('section').appendChild(row);
          }
        }
        </script>"""
        page.route("**/*",lambda route:route.fulfill(content_type="text/html",body=html))
        return page

    def test_dispatch_once(self):
        for app,url in (("instagram",IG),("snapchat",SNAP)):
            page=self.social_page()
            result=dispatch(page,app,url,"Jay","Hi! 🎵",lambda:False,Mock())
            self.assertEqual(result["status"],"completed")
            self.assertEqual(page.locator("section div").all_text_contents(),["Hi! 🎵"])

    def test_existing_draft_or_cancel(self):
        page=self.social_page("prior")
        with self.assertRaisesRegex(RuntimeError,"draft"):
            dispatch(page,"instagram",IG,"Jay","Hello",lambda:False,Mock())
        with self.assertRaises(Cancelled):
            dispatch(page,"instagram",IG,"Jay","Hello",lambda:True,Mock())
        self.assertEqual(page.locator("section div").count(),0)

    def test_changed_chat_before_enter(self):
        page=self.social_page()
        with self.assertRaisesRegex(RuntimeError,"changed"):
            dispatch(page,"instagram",IG,"Jay","Hello",lambda:False,
                     lambda *args:page.locator("h2").evaluate("el=>el.innerText='Other'"))
        self.assertEqual(page.locator("section div").count(),0)
