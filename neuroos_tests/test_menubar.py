"""Local fixture tests for the native companion's bundle and startup routing."""
import os
import json
import sys
import http.client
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
            real = home / "checkout"
            real.mkdir()
            workspace = home / "Neuro OS's project"
            workspace.symlink_to(real, target_is_directory=True)
            (workspace / "memory").mkdir()
            config = workspace / "memory/installation.json"
            config.write_text('{"existing": true}')
            python = workspace / "venv/bin/python"
            python.parent.mkdir(parents=True)
            python.symlink_to("/bin/bash")
            # Recreate the previous 2.8 shell bundle, including an apostrophe in its path.
            old = home / "Applications" / menubar.APP_NAME / "Contents"
            (old / "MacOS").mkdir(parents=True)
            (old / "Resources").mkdir()
            (old / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier":menubar.BUNDLE_ID}))
            old_app, old_launcher = menubar.scripts(workspace, python, 9876)
            exe = old / "MacOS/NeuroOSMenuBar"
            exe.write_text(old_app)
            (old / "Resources/launch.command").write_text(old_launcher)
            def broken(bundle):
                raise RuntimeError("compilation failed")
            with self.assertRaisesRegex(RuntimeError, "compilation failed"):
                menubar.create_app(home, workspace, python, 9876, compiler=broken)
            self.assertEqual(exe.read_text(), old_app)
            def fixture(bundle):
                path = bundle / "Contents/MacOS/NeuroOSMenuBar"
                path.write_bytes(b"native fixture")
                path.chmod(0o700)
            app = menubar.create_app(home, workspace, python, 9876, compiler=fixture)
            self.assertEqual(app, home / "Applications" / menubar.APP_NAME)
            info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
            self.assertTrue(info["LSUIElement"])
            self.assertTrue(info["NSMicrophoneUsageDescription"])
            self.assertTrue(info["NSSpeechRecognitionUsageDescription"])
            self.assertEqual(info["CFBundleIdentifier"], menubar.BUNDLE_ID)
            self.assertEqual(exe.read_bytes(), b"native fixture")
            binding = json.loads((old / "Resources/installation.json").read_text())
            self.assertEqual(binding["workspace"], str(workspace.resolve()))
            self.assertEqual(binding["python"], str(python))
            self.assertEqual(binding["port"], 9876)
            subprocess.run(["bash", "-n", str(old / "Resources/launch.command")], check=True)
            self.assertEqual(config.read_text(), '{"existing": true}')
            self.assertEqual(menubar.create_app(home, workspace, python, 9876), app)
            # Never overwrite an existing companion for another install or port.
            with self.assertRaises(ValueError):
                menubar.create_app(home, workspace, python, 8767)

    def test_terminal_host_checks_access_then_opens_panel_after_bind(self):
        from neuroos.cli import main
        from unittest.mock import Mock
        server = Mock(server_port=8767)
        bundle = Path("/tmp/NeuroOS Menu Bar.app")
        config = {"native_agent":True, "model":"test", "personal_whatsapp":False,
                  "screen_preview":False, "auto_plan":False}
        events=[]
        def make_server(*args,**kwargs):
            events.append("bound")
            return server,kwargs["controller"]
        server.serve_forever.side_effect=lambda:events.append("serving")
        with (patch("sys.platform","darwin"),patch("neuroos.menubar.dashboard_running",return_value=False),
              patch("neuroos.onboarding.settings",return_value=config), patch("builtins.print"),
              patch("neuroos.diagnostics.check_access",return_value=0) as check,
              patch("neuroos.diagnostics.accessibility_report",return_value={"accessibility":True}),
              patch("neuroos.menubar.create_app",return_value=bundle),
              patch("neuroos.onboarding.local_service"), patch("neuroos.onboarding.ensure_model"),
              patch("neuroos.planners.LocalModelPlanner"), patch("neuroos.backends.AutomaticBackend"),
              patch("neuroos.automatic.AutomaticController"),patch("neuroos.server.make_server",side_effect=make_server),
              patch("neuroos.server.webbrowser.open") as browser,
              patch("neuroos.menubar.subprocess.run",side_effect=lambda *a,**kw:events.append("panel")) as opened):
            self.assertEqual(main(["menubar","--terminal"]),0)
            check.assert_called_once_with(request=True)
            self.assertEqual(events,["bound","panel","serving"])
            opened.assert_called_once_with(["/usr/bin/open",str(bundle)],check=True)
            browser.assert_not_called()
            server.server_close.assert_called_once()

    def test_terminal_host_stops_on_denial_or_old_runtime(self):
        with (patch("sys.platform","darwin"),patch("neuroos.menubar.dashboard_running",return_value=True) as running,
              patch("neuroos.onboarding.settings",return_value={"native_agent":True}),
              patch("neuroos.diagnostics.check_access",return_value=1) as check,
              patch("neuroos.onboarding.launch") as launch,patch("neuroos.menubar.create_app") as build):
            with self.assertRaisesRegex(RuntimeError,"already running"):
                menubar.run_from_terminal(8767)
            check.assert_not_called()
            running.return_value=False
            with self.assertRaisesRegex(PermissionError,"Python process"):
                menubar.run_from_terminal(8767)
            launch.assert_not_called()
            build.assert_not_called()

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

    def test_background_requires_setup_and_does_not_open_web(self):
        from neuroos import onboarding
        from neuroos.cli import main
        with patch("neuroos.onboarding.settings", return_value=None), patch("neuroos.onboarding.configure") as configure:
            with self.assertRaisesRegex(ValueError, "setup"):
                onboarding.launch(open_browser=False, interactive=False)
            configure.assert_not_called()
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path.cwd()
            try:
                os.chdir(temp)
                with patch("neuroos.onboarding.settings", return_value=dict(onboarding.DEFAULT)), \
                     patch("neuroos.onboarding.local_service"), patch("neuroos.onboarding.ensure_model") as model, \
                     patch("neuroos.menubar.dashboard_running", return_value=False), \
                     patch("neuroos.server.serve") as serve:
                    self.assertEqual(main(["menubar", "--serve"]), 0)
                    model.assert_called_once_with(interactive=False)
                    self.assertFalse(serve.call_args.kwargs["open_browser"])
                    self.assertEqual(serve.call_args.kwargs["launcher_id"],menubar.workspace_id())
            finally:
                os.chdir(cwd)

    def test_access_report_is_live_and_limited_to_installation(self):
        workspace = menubar.workspace_id()
        server, controller = make_server(0, ":memory:", launcher_id=workspace)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def fetch(identity):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                conn.request("GET", "/api/accessibility", headers={"X-NeuroOS-Workspace":identity})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()
        try:
            self.assertEqual(fetch("other")[0], 403)
            controller.native_agent = True
            ax = {"version":"fixture", "pid":123, "launcher":"menu bar",
                  "bridge":True, "accessibility":False}
            with patch("neuroos.diagnostics.accessibility_report",side_effect=[ax,{**ax,"accessibility":True}]) as check:
                self.assertEqual(fetch(workspace), (200,{**ax,"native_control_enabled":True}))
                self.assertTrue(fetch(workspace)[1]["accessibility"])
                self.assertEqual(check.call_count,2)
                self.assertEqual(check.call_args.kwargs,{})
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            controller.close()

    def test_native_session_to_result_without_loading_html(self):
        workspace = menubar.workspace_id()
        server, controller = make_server(0, ":memory:", launcher_id=workspace)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def request(path, headers, body=None):
            conn = http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)
            try:
                conn.request("GET" if body is None else "POST",path,json.dumps(body) if body is not None else None,headers)
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()
        try:
            self.assertEqual(request("/api/native-session", {})[0],403)
            self.assertEqual(request("/api/native-session", {"X-NeuroOS-Workspace":"other"})[0],403)
            code, session = request("/api/native-session", {"X-NeuroOS-Workspace":workspace})
            self.assertEqual(code,200)
            self.assertEqual(session["workspace"],workspace)
            headers={"Origin": f"http://127.0.0.1:{server.server_port}", "Content-Type":"application/json",
                     "X-NeuroOS-Token":session["token"]}
            code, state=request("/api/start",headers,{"goal":"Calculate 12 * 8"})
            self.assertEqual(code,200)
            for _ in range(15):
                if state["status"]!="running": break
                _,state=request("/api/step",headers,{})
            self.assertEqual(state["status"],"completed")
            self.assertTrue(any("96" in event["message"] for event in state["timeline"]))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            controller.close()

    @unittest.skipUnless(sys.platform == "darwin", "needs macOS SDK")
    def test_native_build_and_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = menubar.create_app(Path(tmp), Path.cwd(), Path(sys.executable), 8767)
            subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)],check=True)

    @unittest.skipUnless(sys.platform == "darwin", "needs Swift on macOS")
    def test_floki_native_utterances(self):
        # Run the actual native state machine with partial and final updates.
        source = next(path for path in menubar.NATIVE_SOURCES if path.name == "FlokiWake.swift")
        checks = """
var idle = FlokiWake(.standby)
precondition(idle.read("I saw Floki open Safari", final: true) == .idle)
precondition(idle.read("Flokiverse open Notes", final: true) == .idle)
precondition(idle.read("Hey", final: false) == .ignore)
precondition(idle.read("Hey Floki", final: false) == .preview(""))
precondition(idle.read("Hey Floki, open", final: false) == .preview("open"))
precondition(idle.read("Hey Floki, open Notes", final: true) == .command("open Notes"))
var one = FlokiWake(.standby)
precondition(one.read("FLOKI open YouTube", final: true) == .command("open YouTube"))
var two = FlokiWake(.standby)
precondition(two.read("Hey, Floki!", final: true) == .listen)
var follow = FlokiWake(.followUp)
precondition(follow.read("Open Finder", final: true) == .command("Open Finder"))
var revised = FlokiWake(.standby)
precondition(revised.read("Floki open Mail", final: false) == .preview("open Mail"))
precondition(revised.read("Loki open Mail", final: true) == .idle)
precondition(FlokiWake.command(in: "Floki open it") == "")
precondition(FlokiWake.command(in: "Hey Floki, open this") == "")
precondition(FlokiWake.command(in: "Hey NeuroOS, open Calendar") == "open Calendar")
precondition(FlokiWake.command(in: "Floki, write a note: Hey Floki!") == "write a note: Hey Floki!")
"""
        subprocess.run(["/usr/bin/xcrun","swift","-"], input=source.read_text()+checks, text=True, check=True)

    def test_native_source_change_rebuilds_same_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"voice.swift"
            builds=[]
            def compile_fixture(bundle):
                exe=bundle/"Contents/MacOS/NeuroOSMenuBar"
                exe.write_text(source.read_text())
                exe.chmod(0o700)
                builds.append(exe.read_text())
            with patch.object(menubar,"NATIVE_SOURCES",(source,)):
                for content in ["old","Floki","Floki"]:
                    source.write_text(content)
                    menubar.create_app(root,root,Path(sys.executable),8767,compiler=compile_fixture)
            self.assertEqual(builds,["old","Floki"])

    def test_install_platform_guard(self):
        with patch("neuroos.menubar.sys.platform", "linux"), self.assertRaisesRegex(ValueError, "macOS only"):
            menubar.install(8767)
