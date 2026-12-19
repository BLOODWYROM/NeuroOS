"""Local fixture tests for the native companion's bundle and startup routing."""
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from neuroos import menubar
from neuroos.server import make_server


class MenuBarTests(unittest.TestCase):
    def test_bundle_binds_existing_workspace_and_python_and_preserves_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            workspace = home / "Neuro OS's project"
            workspace.mkdir()
            (workspace / "memory").mkdir()
            config = workspace / "memory/installation.json"
            config.write_text('{"existing": true}')
            python = workspace / "venv/bin/python"
            python.parent.mkdir(parents=True)
            python.symlink_to("/bin/bash")
            app = menubar.create_app(home, workspace, python, 9876)
            self.assertEqual(app, home / "Applications" / menubar.APP_NAME)
            info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
            self.assertTrue(info["LSUIElement"])
            self.assertEqual(info["CFBundleIdentifier"], menubar.BUNDLE_ID)
            for relative in ("Contents/MacOS/NeuroOSMenuBar", "Contents/Resources/launch.command"):
                script = app / relative
                self.assertTrue(os.access(script, os.X_OK))
                self.assertIn(str(workspace).replace("'", "'\"'\"'"), script.read_text())
                self.assertIn("venv/bin/python", script.read_text())
                self.assertIn("--port 9876", script.read_text())
                subprocess.run(["bash", "-n", str(script)], check=True)
            self.assertEqual(config.read_text(), '{"existing": true}')
            self.assertEqual(menubar.create_app(home, workspace, python, 9876), app)
            # Never overwrite an existing companion for another install or port.
            with self.assertRaises(ValueError):
                menubar.create_app(home, workspace, python, 8767)

    def test_matching_dashboard_opens_existing_without_launching(self):
        server, controller = make_server(0, ":memory:", launcher_id=menubar.workspace_id())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch("neuroos.menubar.subprocess.run") as run, patch("neuroos.onboarding.launch") as launch:
                menubar.open_dashboard(server.server_port)
                run.assert_called_once_with(["/usr/bin/open", f"http://127.0.0.1:{server.server_port}"], check=True)
                launch.assert_not_called()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            controller.close()

    def test_wrong_workspace_or_unidentified_server_is_not_reused(self):
        for identity in (None, "other"):
            server, controller = make_server(0, ":memory:", launcher_id=identity)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with self.assertRaisesRegex(RuntimeError, "occupied"):
                    menubar.dashboard_running(server.server_port)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
                controller.close()

    def test_closed_port_and_startup(self):
        with patch("neuroos.menubar.http.client.HTTPConnection") as conn:
            conn.return_value.request.side_effect = ConnectionRefusedError()
            self.assertFalse(menubar.dashboard_running(8767))
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path.cwd()
            os.chdir(tmp)
            try:
                with patch("neuroos.menubar.open_running_dashboard", return_value=False), patch("neuroos.onboarding.launch") as launch:
                    menubar.open_dashboard(8767)
                    launch.assert_called_once_with(8767)
                    self.assertTrue(Path("memory/.menubar.lock").is_file())
            finally:
                os.chdir(cwd)

    def test_install_platform_guard(self):
        with patch("neuroos.menubar.sys.platform", "linux"), self.assertRaisesRegex(ValueError, "macOS only"):
            menubar.install(8767)
