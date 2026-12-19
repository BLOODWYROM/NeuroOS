"""Native app routing and installed bundle discovery; no real Mac input."""
import plistlib
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock,patch
from neuroos.app_catalog import installed_apps,match_app
from neuroos.missions import MacTools, Mission, parse_mission
from neuroos.multi_agent import route_request
from neuroos.automatic import AutomaticController
from neuroos_tests.test_automatic import FakeDesktop

def app_bundle(root,name,bundle,display=None):
    path=root/(name+".app")/"Contents"
    path.mkdir(parents=True)
    (path/"Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier":bundle,"CFBundleName":display or name}))
    return path.parent

class AppCatalogTests(unittest.TestCase):
    def test_discover_standard_and_nested_apps(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            app_bundle(root,"Music","com.apple.Music")
            app_bundle(root/"Utilities","Example Editor","org.example.editor","Editor")
            app_bundle(root/"Music.app"/"Contents","Embedded Helper","org.example.helper")
            (root/"invalid.app").mkdir()
            apps=installed_apps([root])
            self.assertEqual({a.bundle for a in apps},{"com.apple.Music","org.example.editor"})
            self.assertEqual(match_app("Editor",apps).bundle,"org.example.editor")
            self.assertEqual(match_app("Example Editor.app",apps).bundle,"org.example.editor")

    def test_ambiguous_display_name_not_guessed(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            app_bundle(root,"Example One","org.example.one","Editor")
            app_bundle(root,"Example Two","org.example.two","Editor")
            with self.assertRaises(ValueError):match_app("Editor",installed_apps([root]))

    def test_exact_spoken_commands(self):
        for goal,app in [
            ("Open Music","music"),("Open the Music app","music"),
            ("Hey NeuroOS, please open my Notes application","notes"),
            ("Open Notes on my MacBook","notes"),("Open Google Chrome browser","google chrome"),
            ("Open the app called Music","music"),
        ]:
            with self.subTest(goal=goal):
                self.assertEqual(route_request(goal,native_agent=True,auto_plan=True),Mission("open",app=app))
        self.assertEqual(parse_mission("Open the app called Pixelmator Pro"),Mission("open_named",app="Pixelmator Pro"))
        self.assertEqual(parse_mission("Open YouTube on my MacBook").kind,"website")
        self.assertEqual(parse_mission("Open the website of Amazon on my MacBook").kind,"website")
        self.assertEqual(parse_mission("Please show me all installed apps on my MacBook").kind,"list_apps")
        for goal,app in [
            ("Open the Notes application and create a note","Notes"),
            ("I want you to open the Music app and play a song","Music"),
            ("Open the Music app and start playing songs","Music"),
        ]:
            with self.subTest(goal=goal):
                action=route_request(goal,native_agent=True,auto_plan=True)
                self.assertEqual((action.kind,action.app),("native_gui",app))

    def test_controller_launches_music_and_notes_without_model(self):
        backend=FakeDesktop()
        model=Mock()
        ctrl=AutomaticController(":memory:",backend,model,native_agent=True,auto_plan=True)
        self.addCleanup(ctrl.close)
        for goal,name,bundle in [("Open the Music app","Music","com.apple.Music"),
                                 ("Open Notes on my MacBook","Notes","com.apple.Notes")]:
            def launch(args,**kwargs):
                self.assertEqual(args,["/usr/bin/open","-b",bundle])
                backend.active={"name":name,"bundle":bundle,"pid":100}
            with patch("neuroos.missions.subprocess.run",side_effect=launch) as run:
                ctrl.command("/api/start",{"goal":goal})
                ctrl.worker.join(3)
                self.assertEqual(ctrl.state()["status"],"completed")
                self.assertEqual(ctrl.state()["mission_result"]["app"],name)
                run.assert_called_once()
        model.request.assert_not_called()
        self.assertEqual(backend.captures,0)

    def test_discovered_native_launch_verified_by_bundle_not_display_name(self):
        backend=FakeDesktop()
        tools=MacTools(backend)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            app_bundle(root,"Example Editor","org.example.editor","Editor")
            backend.active={"name":"Editor","bundle":"org.example.editor","pid":100}
            with patch.object(tools,"_app_catalog",return_value=installed_apps([root])),patch("neuroos.missions.subprocess.run") as run:
                self.assertTrue(tools.installed_app("Example Editor"))
                self.assertEqual(tools.open_named("Example Editor",lambda:False)["bundle"],"org.example.editor")
                self.assertEqual(run.call_args.args[0],["/usr/bin/open","-b","org.example.editor"])

if __name__=="__main__":unittest.main()
