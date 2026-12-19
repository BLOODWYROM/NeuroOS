"""No live accounts or streaming services. Chrome uses intercepted HTTPS pages."""
import base64
import importlib.util
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import wave
from unittest.mock import Mock, patch

from neuroos.automatic import AutomaticController
from neuroos.multi_agent import route_request
from neuroos.web_media import Cancelled, MediaBrowser, parse_media, play_in_page
from neuroos_tests.test_automatic import FakeDesktop, wait_finished


def route(goal):
    return route_request(goal, native_agent=True, auto_plan=True)


class WebMediaTests(unittest.TestCase):
    def test_speech(self):
        for text, service, title in [
            ("Play Tere Te on YouTube", "youtube.com", "Tere Te"),
            ("Hey NeuroOS, go and play Tere Te on You Tube.", "youtube.com", "Tere Te"),
            ("Go to YouTube and play Tere Te by AP Dhillon", "youtube.com", "Tere Te by AP Dhillon"),
            ("Open Prime Video then play The Boys", "primevideo.com", "The Boys"),
            ("Watch the movie Dune on Amazon Prime Video", "primevideo.com", "Dune"),
            ("Play Shogun on Jio Hotstar", "hotstar.com", "Shogun"),
            ("Open JioHotstar and play Shogun", "hotstar.com", "Shogun"),
            ("Play This Is Us on Netflix", "netflix.com", "This Is Us"),
            ('Play "Rock and Roll" on example dot com', "example.com", "Rock and Roll"),
        ]:
            with self.subTest(text=text):
                task=route(text)
                self.assertEqual((task.kind,task.app,task.content),("web_media",service,title))
        self.assertEqual(route("Pause YouTube").source,"pause")
        self.assertEqual(route("Resume on Amazon Prime").source,"resume")
        self.assertEqual([x.kind for x in route("Play Tere Te on YouTube then open Notes").actions],
                         ["web_media","open"])
        self.assertEqual([x.kind for x in route("Open Notes then play Tere Te on YouTube").actions],
                         ["open","web_media"])

    def test_unrelated_intents(self):
        self.assertEqual(route("Search YouTube for Tere Te").kind,"website")
        self.assertEqual(route("How do I play Tere Te on YouTube?").kind,"answer")
        self.assertEqual(route("Play Tere Te on Apple Music").kind,"music_control")
        self.assertEqual(route("Write a note: Play Tere Te on YouTube").kind,"draft")
        with self.assertRaisesRegex(ValueError, "web address"):
            route("Play Tere Te on OtherPlayer")
        self.assertIsNone(parse_media("Don't play anything on YouTube"))
        with self.assertRaises(ValueError):
            parse_media("Play videos on studio.local")

    def test_screenshot_routes_once_without_model(self):
        model = Mock()
        ctrl = AutomaticController(":memory:",FakeDesktop(),model,auto_plan=True,native_agent=True)
        self.addCleanup(ctrl.close)
        with patch.object(MediaBrowser,"execute",return_value={"status":"completed","summary":"Playing Tere Te"}) as call:
            ctrl.command("/api/start", {"goal":"Play Tere Te on YouTube"})
            state=wait_finished(ctrl)
            self.assertEqual(state["intent"],"task")
            self.assertEqual(state["mission_result"]["summary"],"Playing Tere Te")
            call.assert_called_once()
            self.assertEqual(call.call_args.args[0].content,"Tere Te")
            model.request.assert_not_called()


def fixture_video():
    # Play a short, locally generated silent WAV using Chromium's real HTML media clock.
    buf=io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(1)
        wav.setframerate(8000)
        wav.writeframes(b"\x80"*40000)
    return '<video width="420" height="230" controls src="data:audio/wav;base64,'+base64.b64encode(buf.getvalue()).decode()+'"></video>'


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Optional Chromium tests")
class PlayerFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.driver=sync_playwright().start()
        try:
            bundled=Path(cls.driver.chromium.executable_path)
            cls.browser=cls.driver.chromium.launch(
                executable_path=str(bundled) if bundled.is_file() else shutil.which("chromium"),headless=True)
        except Exception as exc:
            cls.driver.stop()
            if os.environ.get("NEUROOS_REQUIRE_BROWSER_TESTS")=="1":
                raise
            raise unittest.SkipTest("Chromium unavailable") from exc

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.driver.stop()

    def setUp(self):
        self.page=self.browser.new_page()
        self.addCleanup(self.page.close)
        self.pages={}
        self.visits=[]
        def intercept(route):
            self.visits.append(route.request.url)
            html=self.pages.get(route.request.url,"<h1>Unexpected navigation</h1>")
            route.fulfill(status=200,content_type="text/html",body=html)
        self.page.route("**/*",intercept)
        self.page.set_default_timeout(1500)

    def play(self,command,*,timeout=3):
        return play_in_page(self.page,route(command),lambda:False,Mock(),search_timeout=.8,play_timeout=timeout)

    def test_youtube_advances_then_pause_and_resume(self):
        self.pages["https://www.youtube.com/results?search_query=Tere+Te"]="""
        <ytd-ad-slot-renderer><a id="video-title" href="/watch?v=SPONSORED00">Tere Te</a></ytd-ad-slot-renderer>
        <a id="video-title" href="https://evil.example/watch?v=ABCDEFGHIJK">Tere Te</a>
        <a id="video-title" href="/watch?v=AAAAAA00000">Tere Te Remix</a>
        <ytd-video-renderer><a id="video-title" href="/watch?v=RIGHTVIDEO1&list=extra">Tere Te (Official Video)</a></ytd-video-renderer>"""
        self.pages["https://www.youtube.com/watch?v=RIGHTVIDEO1"]='<div id="movie_player">'+fixture_video()+'</div>'
        outcome=self.play("Play Tere Te on YouTube")
        self.assertEqual(outcome["status"],"completed")
        self.assertTrue(self.visits[-1].endswith("RIGHTVIDEO1"))
        self.assertGreater(self.page.locator("video").evaluate("v=>v.currentTime"),.24)
        transport=MediaBrowser()
        transport._page=self.page
        transport._active=("youtube.com", self.page.url)
        for op in ["Pause", "Resume"]:
            transport._perform(None,route(op+" YouTube"),lambda:False,Mock())
            self.assertEqual(self.page.locator("video").evaluate("v=>v.paused"),op=="Pause")

    def test_media_worker_keeps_player_across_commands(self):
        # Exercise the real owner thread and persistent browser without using a personal profile.
        from playwright.sync_api import BrowserType
        original = BrowserType.launch_persistent_context
        with tempfile.TemporaryDirectory() as folder:
            def launch(browser, profile, **kwargs):
                self.assertEqual(kwargs["channel"], "chrome")
                bundled = Path(browser.executable_path)
                ctx = original(browser, folder, headless=True,
                               executable_path=str(bundled) if bundled.is_file() else shutil.which("chromium"))
                def intercept(req):
                    html = ('<a id="video-title" href="/watch?v=abcdefghijk">Tere Te</a>'
                            if "/results?" in req.request.url else
                            '<div id="movie_player">' + fixture_video() + '</div>')
                    req.fulfill(status=200, content_type="text/html", body=html)
                ctx.route("**/*", intercept)
                return ctx
            with patch.object(BrowserType, "launch_persistent_context", launch), patch(
                    "neuroos.web_media.Path", return_value=Path(folder)):
                player = MediaBrowser()
                try:
                    for command in ("Play Tere Te on YouTube", "Pause YouTube", "Resume YouTube"):
                        result = player.execute(route(command), lambda:False, Mock())
                        self.assertEqual(result["status"], "completed")
                    with self.assertRaisesRegex(ValueError, "active media player"):
                        player.execute(route("Pause Prime Video"), lambda:False, Mock())
                finally:
                    player.close()
                self.assertFalse(player._thread.is_alive())

    def test_hotstar_search_and_watch(self):
        self.pages["https://www.hotstar.com/in/explore"]="""
        <input type=search oninput="document.querySelector('a').hidden=this.value!=='Shogun'">
        <a hidden href="/in/shows/shogun/1234"><img alt="Shogun">Shogun</a>"""
        self.pages["https://www.hotstar.com/in/shows/shogun/1234"] = """<button onclick="location.href='/in/shows/shogun/1234/watch'">Watch Now</button>"""
        self.pages["https://www.hotstar.com/in/shows/shogun/1234/watch"]=fixture_video()
        self.assertEqual(self.play("Play Shogun on JioHotstar")["status"],"completed")

    def test_prime_rejects_purchase_and_trailer(self):
        self.pages["https://www.primevideo.com/search/?phrase=Dune"]='<a href="/detail/BOOK">Dune</a>'
        self.pages["https://www.primevideo.com/detail/BOOK"]="""
        <button aria-label="Play" onclick="window.charged=1">Rent ₹99</button>
        <button aria-label="Play trailer" onclick="window.charged=1">Play</button>
        <button onclick="window.started=1;document.querySelector('video').hidden=false">Watch with Prime</button>""" + fixture_video().replace("<video ","<video hidden ")
        self.assertEqual(self.play("Play Dune on Prime Video")["status"],"completed")
        self.assertTrue(self.page.evaluate("window.started && !window.charged"))

    def test_payment_only_or_stalled_is_not_success(self):
        self.pages["https://www.primevideo.com/search/?phrase=Dune"]='<a href="/detail/BOOK">Dune</a>'
        self.pages["https://www.primevideo.com/detail/BOOK"]='<button onclick="window.charged=1">Buy now</button>'
        with self.assertRaisesRegex(RuntimeError,"unconfirmed"):
            self.play("Play Dune on Prime Video",timeout=.45)
        self.assertFalse(self.page.evaluate("!!window.charged"))
        self.pages["https://www.youtube.com/results?search_query=Tere+Te"]='<a id="video-title" href="/watch?v=abcdefghijk">Tere Te</a>'
        for video in ['<video></video>', '<div class="ad-showing">'+fixture_video()+'</div>']:
            self.pages["https://www.youtube.com/watch?v=abcdefghijk"]='<div id="movie_player">'+video+'</div>'
            with self.assertRaisesRegex(RuntimeError,"unconfirmed"):
                self.play("Play Tere Te on YouTube",timeout=.65)

    def test_redirect_and_ambiguous_controls_do_not_report_success(self):
        self.pages["https://www.youtube.com/results?search_query=Tere+Te"]='<a id="video-title" href="/watch?v=abcdefghijk">Tere Te</a>'
        self.pages["https://www.youtube.com/watch?v=abcdefghijk"] = (
            """<script>history.replaceState({}, "", "/watch?v=WRONGVIDEO1")</script>"""
            + '<div id="movie_player">' + fixture_video() + '</div>')
        with self.assertRaisesRegex(RuntimeError, "changed videos"):
            self.play("Play Tere Te on YouTube")
        self.pages["https://www.primevideo.com/search/?phrase=Dune"]='<a href="/detail/DUNE">Dune</a>'
        self.pages["https://www.primevideo.com/detail/DUNE"]='<button onclick="window.played=1">Play</button>' * 2
        with self.assertRaisesRegex(RuntimeError, "Several Play"):
            self.play("Play Dune on Prime Video")
        self.assertFalse(self.page.evaluate("!!window.played"))

    def test_no_wrong_title_or_login_or_cancel(self):
        self.pages["https://www.primevideo.com/search/?phrase=Dune"]='<a href="/detail/OTHER">Dune Part Two</a>'
        with self.assertRaisesRegex(RuntimeError, "No matching"):
            self.play("Play Dune on Prime Video")
        self.assertEqual(len(self.visits),1)
        self.pages["https://www.primevideo.com/search/?phrase=Dune"]='<input type=password>'
        with self.assertRaisesRegex(RuntimeError,"sign-in"):
            self.play("Play Dune on Prime Video")
        with self.assertRaises(Cancelled):
            play_in_page(self.page,route("Play Tere Te on YouTube"),lambda:True,Mock())
        self.assertEqual(len(self.visits),2)

    def test_other_site_uses_only_same_origin_search(self):
        self.pages["https://example.com/"]='<form action="/search"><input name=q type=search></form>'
        self.pages["https://example.com/search?q=Demo"]='<a href="/videos/demo">Demo</a>'
        self.pages["https://example.com/videos/demo"]=fixture_video()
        with patch("neuroos.web_media.public_ip"):
            self.assertEqual(self.play("Play Demo on example.com")["status"],"completed")
            self.pages["https://example.com/"]='<form action="https://evil.example/search"><input name=q type=search></form>'
            with self.assertRaisesRegex(RuntimeError,"supported search"):
                self.play("Play Demo on example.com")
