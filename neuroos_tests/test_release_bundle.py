import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

# Test the manifest policy separately; CI installs the real wheel bundle.
spec = importlib.util.spec_from_file_location(
    "verify_release", Path(__file__).resolve().parents[1] / "deployment/cloud/verify-release.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ReleaseBundleTests(unittest.TestCase):
    def fixture(self, root):
        for name in ("REVISION", "bootstrap.sh", "install-release.sh", "verify-release.py",
                     "DEPLOYMENT.md", "systemd/floki-hosted.service", "systemd/floki-worker@.service",
                     "systemd/floki-vm-worker@.service", "systemd/hosted.env.example",
                     "systemd/worker.env.example", "wheelhouse/neuroos_agent-1.0.0-py3-none-any.whl"):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("a" * 40 + "\n" if name == "REVISION" else name)
        manifest = [hashlib.sha256(p.read_bytes()).hexdigest() + "  ./" + p.relative_to(root).as_posix()
                    for p in sorted(root.rglob("*")) if p.is_file()]
        (root / "SHA256SUMS").write_text("\n".join(manifest) + "\n")

    def test_exact_membership_and_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            self.assertEqual(module.verify(root), "a" * 40)
            wheel = next((root / "wheelhouse").glob("*.whl"))
            wheel.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                module.verify(root)

    def test_missing_unlisted_and_symlink_rejected(self):
        for mode in ("missing", "unlisted", "symlink"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.fixture(root)
                if mode == "missing":
                    (root / "bootstrap.sh").unlink()
                elif mode == "unlisted":
                    (root / "wheelhouse/other.whl").write_bytes(b"unlisted")
                else:
                    (root / "other").symlink_to(root / "bootstrap.sh")
                with self.assertRaises(ValueError):
                    module.verify(root)

    def test_parent_paths_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            with (root / "SHA256SUMS").open("a") as manifest:
                manifest.write("0" * 64 + "  ./../outside\n")
            with self.assertRaisesRegex(ValueError, "Noncanonical"):
                module.verify(root)
