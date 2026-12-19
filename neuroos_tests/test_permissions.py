"""Verify automatic workflows can start without unnecessary macOS access."""
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from neuroos.backends import AutomaticBackend, NativeBackend
from neuroos.automatic import AutomaticController
from neuroos.missions import MacTools, MissionExecutor, parse_mission
from neuroos.planners import LocalModelPlanner
from neuroos.server import serve

DENIED = {"screen_recording":False,"accessibility":False}


def mock_backend(status=DENIED):
    app=Mock()
    app.localizedName.return_value="TextEdit"
    app.bundleIdentifier.return_value="com.apple.TextEdit"
    app.processIdentifier.return_value=123
    workspace=Mock()
    workspace.frontmostApplication.return_value=app
    appkit=SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda:workspace))
    with patch("sys.platform","darwin"), patch.dict("sys.modules",{"AppKit":appkit}), patch("neuroos.diagnostics.permissions",return_value=status):
        return AutomaticBackend()


class PermissionAwareTests(unittest.TestCase):
    def test_access_check_uses_actual_native_bridge_without_prompt_by_default(self):
        from neuroos.diagnostics import accessibility_report, check_access
        from neuroos.cli import main
        ax = SimpleNamespace(AXIsProcessTrusted=Mock(return_value=False),
            AXIsProcessTrustedWithOptions=Mock(), kAXTrustedCheckOptionPrompt="prompt")
        with patch("sys.platform","darwin"), patch.dict("sys.modules",{"ApplicationServices":ax}), patch.dict("os.environ",{"NEUROOS_LAUNCHER":"menubar"}):
            self.assertEqual(accessibility_report()["launcher"], "menu bar")
            self.assertFalse(accessibility_report()["accessibility"])
            ax.AXIsProcessTrustedWithOptions.assert_not_called()
            with patch("builtins.print"):
                self.assertEqual(main(["access-check", "--request"]), 1)
                ax.AXIsProcessTrustedWithOptions.assert_called_once_with({"prompt":True})
                ax.AXIsProcessTrusted.return_value = True
                self.assertEqual(check_access(), 0)
                ax.AXIsProcessTrustedWithOptions.assert_called_once()
        with patch("sys.platform","linux"):
            self.assertIsNone(accessibility_report()["accessibility"])

    def test_automatic_backend_starts_without_screen_or_accessibility(self):
        backend=mock_backend()
        self.assertEqual(backend.permission_status,DENIED)
        self.assertEqual(backend.frontmost()["bundle"],"com.apple.TextEdit")
        self.assertIsNone(backend._keyboard)
        self.assertIsNone(backend._fusion)

    def test_denied_or_unknown_permission_never_captures_or_types(self):
        for status in [DENIED,{"screen_recording":None,"accessibility":None}]:
            with self.subTest(status=status):
                backend=mock_backend(status)
                with patch("neuroos.diagnostics.permissions",return_value=status), patch("PIL.ImageGrab.grab") as grab:
                    with self.assertRaises(PermissionError): backend.observe()
                    with self.assertRaises(PermissionError): _=backend.pg
                    grab.assert_not_called()
                    self.assertIsNone(backend._keyboard)
                    self.assertIsNone(backend._fusion)

    def test_answer_and_website_launch_work_with_no_permissions(self):
        backend=mock_backend()
        model=LocalModelPlanner("fake-local")
        model.request=Mock(return_value={"message":{"content":"Hello!"}})
        executor=MissionExecutor(MacTools(backend),model)
        with patch("neuroos.diagnostics.permissions",return_value=DENIED), patch("neuroos.missions.subprocess.run") as run:
            reply=executor.execute(parse_mission("Say hello"),lambda:False,lambda *a:None)
            self.assertEqual(reply["text"],"Hello!")
            run.assert_not_called()
            result=executor.execute(parse_mission("Open YouTube"),lambda:False,lambda *a:None)
            self.assertEqual(result["status"],"reported_done")
            run.assert_called_once()
            self.assertIsNone(backend._keyboard)
            self.assertIsNone(backend._fusion)

    def test_arithmetic_falls_back_without_input_permission(self):
        backend=mock_backend()
        with patch("neuroos.diagnostics.permissions",return_value=DENIED), patch("neuroos.missions.subprocess.run") as run:
            result=MissionExecutor(MacTools(backend)).execute(parse_mission("Calculate 5 * 7"),lambda:False,lambda *a:None)
            self.assertEqual(result["text"],"35")
            self.assertIn("without opening or typing",result["detail"])
            run.assert_not_called()

    def test_supervised_backend_remains_strict(self):
        with patch("sys.platform","darwin"),patch("neuroos.diagnostics.permissions",return_value=DENIED):
            with self.assertRaisesRegex(RuntimeError,"Screen Recording"):
                NativeBackend()

    def test_server_uses_automatic_backend_without_strict_startup(self):
        backend=mock_backend()
        server=Mock(server_port=8767)
        ctrl=Mock()
        with patch("sys.platform","darwin"), patch("neuroos.backends.AutomaticBackend",return_value=backend) as auto, patch("neuroos.backends.NativeBackend") as strict, patch("neuroos.server.make_server",return_value=(server,ctrl)):
            serve(8767,":memory:",mode="desktop",open_browser=False)
        auto.assert_called_once()
        strict.assert_not_called()
        server.serve_forever.assert_called_once()
        ctrl.close.assert_called_once()
