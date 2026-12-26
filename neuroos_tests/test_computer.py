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
