"""Only synthetic local sites and credentials are used here."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from neuroos.private_browser import Profile,PrivateBrowser,site_origin


class ProfilePolicyTests(unittest.TestCase):
    def test_origin_and_actions(self):
        self.assertEqual(site_origin("https://EXAMPLE.org/"),"https://example.org")
        for value in ("https://admin@example.org","http://example.org","https://example.org/path",
                      "https://example.org/?q=1","https://127.0.0.1","https://example.org/#x"):
            with self.assertRaises(ValueError):
                site_origin(value)
        with tempfile.TemporaryDirectory() as root:
            browser=PrivateBrowser(root,"https://example.org")
            try:
                self.assertFalse(browser.request({"action":"status"})["saved"])
                for data in ({"action":"forget"},{"action":"open","url":"https://other.org"},
                             {"action":"type","text":"hidden"},{"action":"review"}):
                    with self.assertRaises(ValueError):
                        browser.request(data)
            finally:
                browser.shutdown()

    def test_isolation_and_removal(self):
        with tempfile.TemporaryDirectory() as root:
            first=Profile(root,"https://example.org")
            another=Profile(root,"https://second.org")
            self.assertTrue(first.allowed("https://example.org/news"))
            self.assertFalse(first.allowed("https://example.org.second.org/news"))
            self.assertNotEqual(first.directory,another.directory)
            first.lock()
            try:
                first.directory.mkdir(mode=0o700)
                another.directory.mkdir(mode=0o700)
                with self.assertRaises(ValueError):
                    Profile(root,first.origin).forget()
            finally:
                first.release()
            first.forget()
            self.assertFalse(first.directory.exists())
            self.assertTrue(another.directory.exists())
            first.directory.symlink_to(another.directory,target_is_directory=True)
            with self.assertRaises(ValueError):
                first.forget()
            self.assertTrue(another.directory.exists())


@unittest.skipUnless(os.getenv("NEUROOS_TEST_PRIVATE_UI")=="1","Requires a visible Chromium display")
class PersistentBrowserTests(unittest.TestCase):
    def test_user_login_survives_browser_restart_and_review(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from urllib.parse import parse_qs
        from secrets import token_urlsafe
        from playwright.sync_api import sync_playwright,expect
        from neuroos.server import make_server
        from neuroos.work_store import WorkStore
        password=token_urlsafe(18)
        identifier=token_urlsafe(24)
        class Site(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def do_POST(self):
                data=parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                if data!={"login":["fixture"],"password":[password]}:
                    self.send_error(403)
                    return
                self.send_response(303)
                self.send_header("Set-Cookie","member="+identifier+"; Max-Age=1200; Path=/; HttpOnly; SameSite=Strict")
                self.send_header("Location","/")
                self.end_headers()

            def do_GET(self):
                if self.headers.get("Cookie")=="member="+identifier:
                    html="""<p id="visible">Quarterly results</p><form><span id="hidden">private draft</span></form>
                    <script>getSelection().selectAllChildren(document.querySelector('#visible'))</script>"""
                else:
                    html="""<form method="post"><input name="login"><input name="password" type="password">
                    <button>Sign in</button></form>"""
                self.send_response(200)
                self.send_header("Content-Type","text/html")
                self.end_headers()
                self.wfile.write(html.encode())

        site=ThreadingHTTPServer(("127.0.0.1",0),Site)
        origin=f"http://127.0.0.1:{site.server_port}"
        thread=threading.Thread(target=site.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        with tempfile.TemporaryDirectory() as root:
            profile=Profile(root,origin)
            try:
                profile.open()
                page=profile.page
                page.locator('[name="login"]').fill("fixture")
                page.locator('[name="password"]').fill(password)
                page.locator("button").click()
                expect(page.locator("#visible")).to_be_visible()
                page.locator("#hidden").select_text()
                with self.assertRaises(ValueError):
                    profile.selection()
            finally:
                profile.close()
            # Only this test replaces the HTTPS origin parser for a loopback fixture.
            with patch("neuroos.private_browser.site_origin",return_value=origin):
                dashboard,controller=make_server(0,":memory:",root,private_sites=[origin])
            dashboard_thread=threading.Thread(target=dashboard.serve_forever,daemon=True)
            dashboard_thread.start()
            try:
                with sync_playwright() as p:
                    browser=p.chromium.launch(chromium_sandbox=True)
                    ui=browser.new_page()
                    ui.goto(f"http://127.0.0.1:{dashboard.server_port}/")
                    ui.locator("#private-panel summary").click()
                    expect(ui.locator("#private-status")).to_contain_text("Profile saved")
                    ui.click("#private-open")
                    expect(ui.locator("#private-status")).to_contain_text("Browser open",timeout=25000)
                    ui.click("#private-review")
                    expect(ui.locator("#private-text")).to_have_value("Quarterly results")
                    ui.check("#private-include")
                    ui.fill("#private-text","Approved excerpt")
                    expect(ui.locator("#private-include")).not_to_be_checked()
                    ui.check("#private-include")
                    ui.fill("#objective","Summarize this excerpt")
                    ui.click("#submit-job")
                    expect(ui.locator("#job-detail")).to_contain_text("reviewed-excerpt.txt")
                    store=WorkStore(root)
                    job=store.get(store.list()[0]["id"])
                    self.assertEqual(store.inputs(job["id"])[0]["content"],b"Approved excerpt")
                    for secret in (password,identifier,"private draft","Quarterly results"):
                        self.assertNotIn(secret,str(job))
                    ui.click("#private-close")
                    expect(ui.locator("#private-status")).to_contain_text("Profile saved")
                    ui.once("dialog",lambda d:d.accept())
                    ui.click("#private-forget")
                    expect(ui.locator("#private-status")).to_contain_text("No saved profile")
                    self.assertFalse(profile.directory.exists())
                    browser.close()
            finally:
                dashboard.shutdown()
                dashboard.server_close()
                dashboard_thread.join()
                controller.memory.close()
