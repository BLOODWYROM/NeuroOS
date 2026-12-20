"""Music routes and native adapter tests; Apple Events are mocked on CI."""
import subprocess
import unittest
from unittest.mock import Mock,patch
from neuroos.music import (parse_music,execute_music,CONTROL_SCRIPT,STATUS_SCRIPT,
                           _seed_catalog_search,_exact_play_button)
from neuroos.missions import Mission,MacTools,MissionExecutor,Cancelled
from neuroos.multi_agent import route_request
from neuroos.automatic import AutomaticController
from neuroos.native_agent import MacAX
from neuroos_tests.test_automatic import FakeDesktop
from neuroos_tests.test_native_agent import FakeAX

def route(goal):
    return route_request(goal,native_agent=True,auto_plan=True)

def result(out="",err="",code=0):
    return subprocess.CompletedProcess([],code,stdout=out,stderr=err)

def state(kind="playing",title="Blinding Lights",artist="The Weeknd"):
    return result(f"{kind}\n{title}\n{artist}\n")

class MusicTests(unittest.TestCase):
    def setUp(self):
        self.backend=FakeDesktop()
        self.model=Mock()
        self.executor=MissionExecutor(MacTools(self.backend),self.model)
        self.goal="Open Apple Music and play Blinding Lights by The Weeknd"
        self.track=route(self.goal)
        self.progress=Mock()

    def test_natural_route(self):
        for goal in ("Open Apple Music and play music","Open Music and start playing music",
                     "Please play some music","Open the Apple Music app and play a song",
                     "Play a song from my library on Apple Music"):
            with self.subTest(goal=goal):
                self.assertEqual(route(goal),Mission("music_control",app="music",source="play"))
        for goal in (self.goal,'Play "Blinding Lights" by The Weeknd on Apple Music',
                     "Play the song Blinding Lights by The Weeknd","Play Blinding Lights by The Weeknd"):
            with self.subTest(goal=goal):
                self.assertEqual(route(goal),Mission("music_control","Blinding Lights","music",source="track",label="The Weeknd"))
        self.assertEqual(route("Open Apple Music"),Mission("open",app="apple music"))
        self.assertEqual(route("How do I play a song in Apple Music?").kind,"answer")
        self.assertIsNone(parse_music("Play Minecraft"))
        self.assertIsNone(parse_music("Play Friends on Netflix"))
        self.assertIsNone(parse_music("Play a song by Taylor Swift on Spotify"))
        self.assertEqual(route('Play "Stand by Me" on Apple Music').content,"Stand by Me")

    def test_transport_and_multi_task(self):
        for goal,op in [("Pause music","pause"),("Resume music","play"),("Next song","next"),
                        ("Stop music","stop"),("Previous track","previous")]:
            with self.subTest(goal=goal):
                self.assertEqual(route(goal).source,op)
        self.assertEqual([a.kind for a in route("Open Music and play music then open Notes").actions],["music_control","open"])
        self.assertEqual([a.source for a in route("Open Music and play music then pause music").actions],["play","pause"])

    def test_control_script_receives_arguments_and_verifies(self):
        with patch("neuroos.music.subprocess.run",side_effect=[result("accepted\n"),state()]) as run:
            outcome=self.executor.execute(self.track,lambda:False,self.progress)
        self.assertEqual(outcome["summary"],"Now playing: Blinding Lights — The Weeknd")
        self.assertEqual(outcome["status"],"completed")
        args=run.call_args_list[0]
        self.assertEqual(args.args[0],["/usr/bin/osascript","-","track","Blinding Lights","The Weeknd"])
        self.assertEqual(args.kwargs["input"],CONTROL_SCRIPT)
        self.assertNotIn("Blinding Lights",args.kwargs["input"])
        self.assertEqual(run.call_args_list[1].kwargs["input"],STATUS_SCRIPT)
        self.model.request.assert_not_called()

    def test_do_not_report_wrong_song_or_artist(self):
        for title,artist in [("Wrong Track","The Weeknd"),("Blinding Lights","Other artist")]:
            with self.subTest(title=title,artist=artist),patch("neuroos.music.subprocess.run",side_effect=[result("accepted\n")]+[state(title=title,artist=artist)]*8) as run,patch("neuroos.music.time.sleep"):
                with self.assertRaisesRegex(RuntimeError,"did not report the requested"):
                    execute_music(self.executor,self.track,lambda:False,self.progress)
                self.assertEqual(sum(c.kwargs["input"]==CONTROL_SCRIPT for c in run.call_args_list),1)

    def test_automation_permission_and_timeout_actionable(self):
        with patch("neuroos.music.subprocess.run",return_value=result(err="Not authorized to send Apple events. (-1743)",code=1)) as run:
            with self.assertRaisesRegex(PermissionError,"Privacy & Security → Automation"):
                execute_music(self.executor,self.track,lambda:False,self.progress)
            run.assert_called_once()
        with patch("neuroos.music.subprocess.run",side_effect=subprocess.TimeoutExpired("osascript",45)):
            with self.assertRaisesRegex(RuntimeError,"permission prompt"):
                execute_music(self.executor,self.track,lambda:False,self.progress)

    def test_missing_and_ambiguous_are_not_success(self):
        with patch("neuroos.music.subprocess.run",side_effect=[result("missing\n"),state("stopped","","")]) as run:
            with self.assertRaisesRegex(ValueError,"not in your Music library"):
                execute_music(self.executor,self.track,lambda:False,self.progress)
            self.assertEqual(run.call_count,2)
        with patch("neuroos.music.subprocess.run",return_value=result("ambiguous\n")):
            with self.assertRaisesRegex(ValueError,"Multiple songs"):
                execute_music(self.executor,self.track,lambda:False,self.progress)

    def test_empty_library_catalog_fallback_does_not_trust_ai(self):
        self.executor.music_catalog_enabled=True
        self.executor.tools.open_app=Mock(return_value={"name":"Music","bundle":"com.apple.Music","pid":10})
        with patch("neuroos.music.subprocess.run",side_effect=[result("missing\n"),state("stopped","","")]+[state(title="Wrong song")]*8),patch("neuroos.native_agent.MacAX"),patch("neuroos.music._seed_catalog_search",return_value=False),patch("neuroos.music._exact_play_button",return_value=None),patch("neuroos.native_agent.run_agent",return_value={"status":"reported_done"}) as agent,patch("neuroos.music.time.sleep"):
            with self.assertRaisesRegex(RuntimeError,"catalog playback could not be verified"):
                execute_music(self.executor,self.track,lambda:False,self.progress)
            self.assertIn("Blinding Lights",agent.call_args.args[2])
            self.assertIn("The Weeknd",agent.call_args.args[2])
        with patch("neuroos.music.subprocess.run",side_effect=[result("missing\n"),state("stopped","",""),state()]),patch("neuroos.native_agent.MacAX"),patch("neuroos.music._seed_catalog_search",return_value=True) as search,patch("neuroos.music._exact_play_button",return_value=None),patch("neuroos.native_agent.run_agent"),patch("neuroos.music.time.sleep"):
            self.assertEqual(execute_music(self.executor,self.track,lambda:False,self.progress)["status"],"completed")
            self.assertEqual(search.call_args.args[1],"Blinding Lights The Weeknd")

    def test_state_verification_for_general_play_pause_skip(self):
        for goal,outputs,expect in [
            ("Play music",[result("accepted\n"),state()],"Now playing"),
            ("Pause music",[result("accepted\n"),state("paused")],"Music paused"),
            ("Stop music",[result("accepted\n"),state("stopped","","")],"Music stopped"),
            ("Next song",[state(),result("accepted\n"),state(title="Save Your Tears")],"Now playing"),
        ]:
            with self.subTest(goal=goal),patch("neuroos.music.subprocess.run",side_effect=outputs):
                self.assertTrue(execute_music(self.executor,route(goal),lambda:False,self.progress)["summary"].startswith(expect))

    def test_cancel_before_dispatch(self):
        with patch("neuroos.music.subprocess.run") as run:
            with self.assertRaises(Cancelled):
                execute_music(self.executor,self.track,lambda:True,self.progress)
            run.assert_not_called()

    def test_controller_executes_music_instead_of_ai(self):
        ctrl=AutomaticController(":memory:",self.backend,executor=self.executor,native_agent=True,auto_plan=True)
        self.addCleanup(ctrl.close)
        with patch("neuroos.music.subprocess.run",side_effect=[result("accepted\n"),state()]):
            ctrl.command("/api/start",{"goal":self.goal})
            ctrl.worker.join(4)
            self.assertEqual(ctrl.state()["status"],"completed")
            self.assertEqual(ctrl.state()["mission_result"]["summary"],"Now playing: Blinding Lights — The Weeknd")
        self.model.request.assert_not_called()

    def test_intezaar_permission_recovery_from_panel(self):
        front={"name":"Music","bundle":"com.apple.Music","pid":10}
        self.executor.tools.open_app=Mock(return_value=front)
        ax=FakeAX()
        ax.trusted=False
        ax.kAXTrustedCheckOptionPrompt="prompt"
        ax.AXIsProcessTrustedWithOptions=Mock(return_value=False)
        ctrl=AutomaticController(":memory:", self.backend, executor=self.executor, native_agent=True)
        self.addCleanup(ctrl.close)
        with (patch.dict("os.environ", {"NEUROOS_LAUNCHER":"menubar"}),
              patch.dict("sys.modules", {"ApplicationServices":ax}),
              patch("neuroos.native_agent._access_prompted",False),
              patch("neuroos.music.subprocess.run",side_effect=[result("missing"),state("stopped","","")]*2)):
            for _ in range(2):
                ctrl.command("/api/start",{"goal":"Play Intezaar on Apple Music"})
                ctrl.worker.join(3)
                self.assertEqual(ctrl.state()["status"],"failed")
                summary=ctrl.state()["mission_result"]["summary"]
                self.assertIn("Check app access",summary)
                self.assertNotIn("VS Code",summary)
                detail=ctrl.state()["mission_result"]["detail"]
                self.assertIn("menubar --terminal",detail)
                self.assertIn("PID",detail)
                self.assertNotIn(summary,detail)
            ax.AXIsProcessTrustedWithOptions.assert_called_once_with({"prompt":True})
            self.assertFalse(ax.calls)
            ax.trusted=True
            MacAX(self.backend,front,lambda:False,api=ax)

    def test_catalog_exact_title_with_artist_without_planner(self):
        self.executor.music_catalog_enabled=True
        self.executor.planner=None
        self.executor.tools.open_app=Mock(return_value={"name":"Music","bundle":"com.apple.Music","pid":10})
        track=route("Play Intezaar on Apple Music")
        button=Mock(pressable=True,enabled=True,label="Play Intezaar by Artist")
        with (patch("neuroos.native_agent.MacAX") as driver,
              patch("neuroos.music._seed_catalog_search",return_value=True),
              patch("neuroos.music.time.sleep"),
              patch("neuroos.music.subprocess.run",side_effect=[result("missing"),state("stopped","",""),state(title="Intezaar",artist="Artist")])):
            driver.return_value.snapshot.return_value=[button]
            outcome=execute_music(self.executor,track,lambda:False,self.progress)
            self.assertIn("Intezaar",outcome["summary"])
            driver.return_value.perform.assert_called_once()
            driver.return_value.snapshot.return_value=[button,button]
            self.assertIsNone(_exact_play_button(driver.return_value,track))

    def test_search_only_targeted_field_and_explicit_play(self):
        front={"name":"Music","bundle":"com.apple.Music","pid":10}
        self.backend.active=front
        ax=FakeAX()
        ax.data={
            "app":{"AXFocusedWindow":"window","AXFocusedUIElement":"editor"},
            "window":{"AXRole":"AXWindow","AXTitle":"Music","AXChildren":["editor","play"]},
            "editor":{"AXRole":"AXTextField","AXSubrole":"AXSearchField","AXTitle":"Search","AXValue":"Old search"},
            "play":{"AXRole":"AXButton","AXTitle":"Play Blinding Lights by The Weeknd","AXEnabled":True},
        }
        driver=MacAX(self.backend,front,lambda:False,api=ax)
        ax.AXUIElementCopyActionNames=Mock(side_effect=lambda ref,_:(0,["AXConfirm"] if ref=="editor" else ["AXPress"]))
        self.assertTrue(_seed_catalog_search(driver,"Blinding Lights The Weeknd",lambda:False,self.progress))
        self.assertEqual(ax.data["editor"]["AXValue"],"Blinding Lights The Weeknd")
        self.assertEqual(_exact_play_button(driver,self.track).ref,"play")
        ax.data["editor"]["AXTitle"]="Note editor";ax.data["editor"]["AXSubrole"]=""
        self.assertFalse(_seed_catalog_search(driver,"not a search field",lambda:False,self.progress))
        self.assertEqual(ax.data["editor"]["AXValue"],"Blinding Lights The Weeknd")

if __name__=="__main__":
    unittest.main()
