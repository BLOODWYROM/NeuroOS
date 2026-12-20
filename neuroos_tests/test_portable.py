import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from neuroos.missions import MissionExecutor, parse_mission
from neuroos.portable import AppEntry, PortableBackend, PortableTools, linux_apps, windows_apps


class PortableTests(unittest.TestCase):
    def test_windows_catalog_and_dispatch(self):
        row={"Name":"Example Editor","AppID":"Example.Editor_123!App"}
        run=Mock(return_value=SimpleNamespace(stdout=json.dumps(row)))
        entries=windows_apps(run)
        self.assertEqual(entries,[AppEntry(row["Name"],row["AppID"])])
        self.assertIn("Get-StartApps",run.call_args.args[0][-1])
        with patch("neuroos.portable.windows_apps",return_value=entries), patch("neuroos.portable.subprocess.Popen") as launch:
            executor=MissionExecutor(PortableTools(PortableBackend("win32")))
            result=executor.execute(parse_mission("Open app Example Editor"),lambda:False,lambda *a:None)
            self.assertEqual(result["status"],"reported_done")
            self.assertEqual(launch.call_args.args[0],["explorer.exe","shell:AppsFolder\\"+row["AppID"]])
            self.assertIn("Example Editor",executor.execute(parse_mission("List installed apps"),lambda:False,lambda *a:None)["text"])

    def test_linux_catalog_and_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/"editor.desktop").write_text("[Desktop Entry]\nType=Application\nName=Example Editor\nExec=trusted-editor\n")
            (root/"hidden.desktop").write_text("[Desktop Entry]\nType=Application\nName=Hidden\nNoDisplay=true\n")
            entries=linux_apps([root])
            self.assertEqual(entries,[AppEntry("Example Editor",str(root/"editor.desktop"))])
            with patch("neuroos.portable.linux_apps",return_value=entries), patch("neuroos.portable.shutil.which",return_value="/usr/bin/gio"), patch("neuroos.portable.subprocess.run") as run:
                tools=PortableTools(PortableBackend("linux"))
                self.assertEqual(tools.list_apps(),["Example Editor"])
                self.assertTrue(tools.open_named("Example Editor",lambda:False)["dispatched"])
                self.assertEqual(run.call_args.args[0],["/usr/bin/gio","launch",str(root/"editor.desktop")])

    def test_no_screen_or_keyboard_on_portable(self):
        backend=PortableBackend("linux")
        with self.assertRaises(PermissionError): backend.observe()
        with self.assertRaises(PermissionError): _=backend.pg
        result=MissionExecutor(PortableTools(backend)).execute(parse_mission("Calculate 2+3"),lambda:False,lambda *a:None)
        self.assertEqual(result["text"],"5")

    def test_linux_website_dispatch(self):
        with patch("neuroos.portable.shutil.which",return_value="/usr/bin/xdg-open"),patch("neuroos.portable.subprocess.Popen") as launch:
            PortableTools(PortableBackend("linux")).open_websites(["example.org","youtube"],lambda:False)
            self.assertEqual(launch.call_count,2)
            self.assertEqual(launch.call_args_list[0].args[0],["/usr/bin/xdg-open","https://example.org/"])
