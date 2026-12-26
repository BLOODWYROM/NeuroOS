import base64
import io
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from PIL import Image

from neuroos.computer import Computer, checked_frame, validate_input
from neuroos.sandbox import DockerConfig


def screen():
    file=io.BytesIO()
    Image.new("RGB",(1120,700),"navy").save(file,"PNG")
    return {"png":base64.b64encode(file.getvalue()).decode()}


class InputTests(unittest.TestCase):
    def test_bounded_operations(self):
        for bad in [None,{"action":[]},{"action":"shell"},{"action":"launch","app":"unknown"},
                    {"action":"read","name":"secret"},{"action":"key","key":"Return --repeat 12"},
                    {"action":"type","text":"unapproved\n"},{"action":"click","x":1120,"y":0,"button":1,"count":1},
                    {"action":"scroll","x":0,"y":0,"steps":0},{"action":"move","x":False,"y":5},
                    {"action":"drag","x":10,"y":10,"end_x":11,"end_y":-2},{"action":"view","extra":1}]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                validate_input(bad)
        with self.assertRaises(ValueError):
            validate_input({"action":"read","name":"../outside"},files=True)
        validate_input({"action":"key","key":"ctrl+shift+s"})

    def test_input_cannot_be_replayed_on_identical_pixels(self):
        c=Computer.__new__(Computer)
        c.epoch="first";c.actions=0;c.started=time.monotonic()
        with patch.object(c,"_rpc",return_value=screen()) as rpc:
            rev=c.perform({"action":"view"})["revision"]
            after=c.perform({"action":"key","key":"End"},rev)
            self.assertNotEqual(after["revision"],rev)
            with self.assertRaisesRegex(ValueError,"changed"):
                c.perform({"action":"key","key":"Return"},rev)
            self.assertEqual(sum(x.args[0]["action"]=="key" for x in rpc.call_args_list),1)


@unittest.skipUnless(os.getenv("NEUROOS_TEST_COMPUTER_IMAGE"),"Requires a real isolated graphical computer image")
class LiveComputerTests(unittest.TestCase):
    def test_real_x11_keyboard_pointer_files_and_isolation(self):
        config=DockerConfig(os.environ["NEUROOS_TEST_COMPUTER_IMAGE"],os.getenv("NEUROOS_TEST_DOCKER_SOCKET","/var/run/docker.sock"))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            one=Computer(config,root/"one",lambda:False)
            try:
                def view():
                    return one.perform({"action":"view"})
                initial=view()
                self.assertGreater(len(checked_frame(initial["png"])),1000)
                typed=one.perform({"action":"type","text":"printf 'verified' > /workspace/probe.txt"},initial["revision"])
                self.assertNotEqual(initial["png"],typed["png"])
                one.perform({"action":"key","key":"Return"},typed["revision"])
                time.sleep(.35)
                self.assertEqual(one.perform({"action":"read","name":"probe.txt"},view()["revision"]),b"verified")
                upload={"action":"put","file":"YWJj","name":"draft.txt"}
                one.perform(upload,view()["revision"])
                self.assertEqual(one.perform({"action":"read","name":"draft.txt"},view()["revision"]),b"abc")
                before=view()
                one.perform({"action":"launch","app":"calculator"},before["revision"])
                time.sleep(.4)
                calc=view()
                self.assertNotEqual(before["png"],calc["png"])
                one.perform({"action":"click","x":200,"y":220,"button":1,"count":1},calc["revision"])
                two=Computer(config,root/"two",lambda:False)
                try:
                    other=two.perform({"action":"view"})
                    with self.assertRaisesRegex(ValueError,"Guest could not"):
                        two.perform({"action":"read","name":"probe.txt"},other["revision"])
                finally:
                    two.close()
            finally:
                one.close()
            self.assertFalse(list(root.rglob("neuroos-*.json")))


class ControlTests(unittest.TestCase):
    def setUp(self):
        from neuroos.work_store import WorkStore
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = WorkStore(directory.name)

    def test_job_consent_and_followups(self):
        for options in ({"direct_chat":True},{"network_allowed":True},{"external_model_allowed":True},
                        {"mcp_allowed":True},{"connector_allowed":True},{"requested_model":"other"}):
            with self.assertRaises(ValueError):
                self.store.create("Desktop",computer_mode="agent",**options)
        job = self.store.create("hello",computer_mode="manual",effort="auto",output_check="auto")
        self.assertFalse(job["direct_chat"])
        self.assertEqual(job["status"],"paused")
        self.assertIsNone(self.store.claim())
        self.store.cancel(job["id"])
        for permission in ("network_allowed","external_model_allowed"):
            with self.assertRaises(ValueError):
                self.store.create("repeat",parent_id=job["id"],**{permission:True})

    def test_private_socket(self):
        from neuroos.computer_service import ComputerService, computer_request
        job = self.store.create("Manual",computer_mode="manual")["id"]
        service = ComputerService(self.store,object())
        try:
            service.start()
        except PermissionError:
            if os.getenv("CI") or os.getenv("NEUROOS_TEST_COMPUTER_IMAGE"):
                raise
            self.skipTest("This executor denies AF_UNIX. Required in CI.")
        self.addCleanup(service.close)
        self.assertEqual(service.path.stat().st_mode & 0o777,0o600)
        with self.assertRaisesRegex(ValueError,"No active desktop"):
            computer_request(self.store,job,{"action":"view"})

    def test_control_handoff(self):
        from neuroos.computer_service import ComputerService, computer_request
        job = self.store.create("Manual",computer_mode="manual")["id"]
        service = ComputerService(self.store,object())
        self.addCleanup(service.close)
        def send(data):
            return service.manual(job,data)
        with self.assertRaises(ValueError):
            send({"action":"view"})
        with patch("neuroos.computer_service.Computer") as guest:
            instance = guest.return_value
            instance.perform.return_value = {**screen(),"revision":"r"}
            first = send({"action":"take"})
            second = send({"action":"take"})
            action = {"action":"input","revision":"r","command":{"action":"type","text":"private keystrokes"}}
            with self.assertRaises(ValueError):
                send({**action,"control":first["control"]})
            action["control"] = second["control"]
            send(action)
            self.assertNotIn("private keystrokes",str(self.store.get(job)))
            self.store.resume(job)
            with self.assertRaises(ValueError):
                send(action)
            self.store.pause(job)
            with self.assertRaises(ValueError):
                send(action)
            self.store.cancel(job)
            service.reap()
            instance.close.assert_called_once()
            self.assertFalse(service.sessions)

    def test_exact_approval_and_evidence(self):
        from neuroos.work_runtime import WorkRuntime
        from unittest.mock import Mock
        job = self.store.create("Open calculator",computer_mode="agent")["id"]
        model = Mock(vision_model="vision")
        model.name_for_job.return_value = "vision"
        desktop = Mock()
        desktop.agent.return_value = {**screen(),"revision":"rev","seconds":10,"actions":0}
        def decide(job,context):
            self.assertTrue(context["_images"])
            seq = context["desktop"]["screen"]
            if job["rounds"]==0:
                return {"kind":"tools","calls":[{"tool":"computer_control","arguments":{
                    "screen":seq,"command_json":'{"action":"launch","app":"calculator"}'}}]}
            return {"kind":"answer","text":"Calculator opened","evidence":[] if job["rounds"]==1 else [seq]}
        model.decide.side_effect = decide
        runtime = WorkRuntime(self.store,model,computers=desktop)
        runtime.run(self.store.claim())
        self.assertEqual(desktop.agent.call_count,1)
        pending = self.store.get(job)["pending"]
        self.assertEqual(pending["call"]["tool"],"computer_control")
        self.store.decide(job,True,pending["id"])
        runtime.run(self.store.claim())
        desktop.agent.assert_called_with(job,{"action":"launch","app":"calculator"},"rev")
        self.assertEqual(desktop.agent.call_count,2)
        self.assertEqual(self.store.get(job)["status"],"delivered")
        self.assertEqual(model.decide.call_count,3)
