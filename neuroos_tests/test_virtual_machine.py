import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from neuroos.virtual_machine import VMConfig,configured_computer,VirtualComputer
from neuroos.computer import checked_frame


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


class ImageTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for name in ("kernel","initrd.gz"):
            (self.root/name).write_bytes(name.encode())
        manifest=self.root/"SHA256SUMS"
        manifest.write_text("".join(digest(self.root/f)+"  "+f+"\n" for f in ("kernel","initrd.gz")))
        self.image="sha256:"+digest(manifest)

    def test_strict_guest_identity(self):
        config=VMConfig(self.image,self.root,"qemu-tcg")
        config.verify()
        (self.root/"kernel").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"checksum"):
            config.verify()
        (self.root/"SHA256SUMS").write_text("altered")
        with self.assertRaisesRegex(ValueError,"identity"):
            config.verify()

    def test_no_fallback_or_shared_devices(self):
        with patch("shutil.which",return_value="/bin/qemu-system-x86_64"),patch("os.geteuid",return_value=1000),patch("os.access",return_value=False):
            cmd=VMConfig(self.image,self.root,"qemu-tcg").command()
            self.assertEqual(cmd[cmd.index("-nic")+1],"none")
            for option in ("-drive","-virtfs","-netdev","-fsdev","-vnc"):
                self.assertNotIn(option,cmd)
            with self.assertRaisesRegex(RuntimeError,"KVM unavailable"):
                VMConfig(self.image,self.root,"qemu-kvm").command()
            with self.assertRaises(ValueError):
                configured_computer(self.image,"default",self.root,None)


@unittest.skipUnless(os.environ.get("NEUROOS_TEST_VM_BUNDLE"),"Needs real QEMU and Linux bundle")
class LiveVMTests(unittest.TestCase):
    def test_two_distinct_kernels_and_ephemeral_files(self):
        root=Path(os.environ["NEUROOS_TEST_VM_BUNDLE"])
        pin="sha256:"+digest(root/"SHA256SUMS")
        config=configured_computer(pin,os.getenv("NEUROOS_TEST_VM_RUNTIME","qemu-tcg"),root,None)
        guests=[]
        processes=[]
        try:
            for _ in range(2):
                # Capture only guest boot diagnostics on this synthetic CI image.
                console=root/"boot.log"
                cmd=config.command()
                cmd[cmd.index("-serial")+1]="file:"+str(console)
                cmd[cmd.index("-append")+1]+=" console=ttyS0"
                try:
                    with patch.object(VMConfig,"command",return_value=cmd):
                        vm=VirtualComputer(config,lambda:False,diagnostics=None)
                except Exception:
                    if console.exists():
                        print(console.read_text(errors="replace")[-1700:])
                    raise
                guests.append(vm)
                processes.append(vm.process)
                frame=vm.perform({"action":"view"})
                self.assertGreater(len(checked_frame(frame["png"])),1000)
                if len(guests)==1:
                    typed=vm.perform({"action":"type","text":"echo hello > test.txt"},frame["revision"])
                    vm.perform({"action":"key","key":"Return"},typed["revision"])
                    frame=vm.perform({"action":"view"})
                    self.assertEqual(vm.perform({"action":"read","name":"test.txt"},frame["revision"]),b"hello\n")
                else:
                    self.assertNotEqual(guests[0].boot,guests[1].boot)
                    with self.assertRaisesRegex(ValueError,"Guest could not"):
                        vm.perform({"action":"read","name":"test.txt"},frame["revision"])
        finally:
            for vm in guests:
                vm.close()
        self.assertTrue(all(process.poll() is not None for process in processes))
