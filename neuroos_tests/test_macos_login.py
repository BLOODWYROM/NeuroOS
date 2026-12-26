from pathlib import Path
import plistlib
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from neuroos import macos_login as login


class LoginTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "Library" / "LaunchAgents" / "Floki.plist"
        change = patch.object(login, "PLIST", path)
        change.start()
        self.addCleanup(change.stop)
        self.config = login.definition(login.ROOT, "/Floki Mac/.venv/bin/python",
                                       "/path with spaces/ollama", login.DEFAULT_MODEL)

    def test_roundtrip_private_plist_and_no_shell(self):
        login.save(login.PLIST, self.config)
        self.assertEqual(login.current(login.PLIST), self.config)
        self.assertEqual(stat.S_IMODE(login.PLIST.stat().st_mode), 0o600)
        config = plistlib.loads(login.PLIST.read_bytes())
        self.assertTrue(config["RunAtLoad"] and config["KeepAlive"])
        self.assertEqual(config["ProgramArguments"][0], "/Floki Mac/.venv/bin/python")
        self.assertEqual(config["ProgramArguments"][5], "/path with spaces/ollama")
        self.assertEqual(config["WorkingDirectory"], str(login.ROOT))
        self.assertEqual(set(config["EnvironmentVariables"]), {"PATH", "PYTHONUNBUFFERED"})

    def test_worker_waits_for_model(self):
        states = dict(dashboard="offline", worker="offline", Ollama="offline")
        self.assertEqual(list(login.needed(states)), ["dashboard", "Ollama"])
        states.update(dashboard="online", Ollama="missing model")
        self.assertEqual(list(login.needed(states)), [])
        states.update(Ollama="online")
        self.assertEqual(list(login.needed(states)), ["worker"])
        for state in ["starting", "online", "unresponsive", "different model"]:
            states.update(worker=state)
            self.assertEqual(list(login.needed(states)), [])
        states.update(dashboard="port 8765 busy")
        self.assertEqual(list(login.needed(states)), [])

    def test_no_browser_or_extra_permissions(self):
        args = login.commands(sys.executable, "/usr/local/bin/ollama", login.DEFAULT_MODEL)
        self.assertIn("--no-browser", args["dashboard"])
        self.assertEqual(args["worker"][3:], ["worker", "--model", login.DEFAULT_MODEL,
                                              "--research", "--concurrency", "2"])
        self.assertEqual(args["Ollama"], ["/usr/local/bin/ollama", "serve"])

    @patch.object(login, "launchctl")
    def test_install_twice_then_uninstall(self, ctl):
        ctl.side_effect = [False, True, True, True, True]
        login.configure(self.config)
        login.configure(self.config)
        login.configure(None)
        self.assertEqual([call.args[0] for call in ctl.call_args_list],
                         ["print", "bootstrap", "print", "print", "bootout"])
        self.assertFalse(login.PLIST.exists())

    @patch.object(login, "launchctl")
    def test_bootstrap_failure_rolls_back(self, ctl):
        ctl.side_effect = [False, RuntimeError("bootstrap failed")]
        with self.assertRaises(RuntimeError):
            login.configure(self.config)
        self.assertFalse(login.PLIST.exists())
        login.save(login.PLIST, self.config)
        ctl.side_effect = [True, True, RuntimeError("bootstrap failed"), True]
        with self.assertRaises(RuntimeError):
            login.configure(dict(self.config, ThrottleInterval=20))
        self.assertEqual(login.current(login.PLIST), self.config)

    def test_unrelated_installation_and_symlink_are_left_alone(self):
        login.save(login.PLIST, dict(self.config, WorkingDirectory="/different"))
        with self.assertRaises(ValueError):
            login.configure(None)
        self.assertTrue(login.PLIST.exists())
        link = login.PLIST.with_suffix(".link")
        link.symlink_to(login.PLIST)
        with self.assertRaises(ValueError):
            login.current(link)

    @patch.object(login, "launchctl", return_value=True)
    def test_unmanaged_service(self, ctl):
        with self.assertRaises(RuntimeError):
            login.configure(self.config)
        self.assertEqual(ctl.call_count, 1)
        self.assertFalse(login.PLIST.exists())
