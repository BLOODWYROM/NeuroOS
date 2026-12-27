"""Validate exact bundle membership and SHA-256 before offline installation."""
from pathlib import Path
import hashlib
import re
import sys


def verify(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Release directory must not be a symlink")
    manifest = root / "SHA256SUMS"
    if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 1_000_000:
        raise ValueError("Invalid release manifest")
    expected = {}
    for line in manifest.read_text(encoding="ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  \./([A-Za-z0-9_./+!@-]+)", line)
        if not match:
            raise ValueError("Malformed release manifest")
        digest, name = match.groups()
        if any(part in ("", ".", "..") for part in name.split("/")) or name in expected:
            raise ValueError("Noncanonical or duplicate release path")
        expected[name] = digest
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError("Unexpected release filesystem entry")
        if path.is_file() and path != manifest:
            name = path.relative_to(root).as_posix()
            actual.add(name)
            if name not in expected:
                raise ValueError("Unlisted release file: " + name)
            with path.open("rb") as stream:
                hasher = hashlib.sha256()
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(block)
                digest = hasher.hexdigest()
            if digest != expected[name]:
                raise ValueError("Release checksum mismatch: " + name)
    if actual != set(expected):
        raise ValueError("Release files missing")
    required = {"REVISION", "bootstrap.sh", "install-release.sh", "verify-release.py",
                "DEPLOYMENT.md", "systemd/floki-hosted.service", "systemd/floki-worker@.service",
                "systemd/floki-vm-worker@.service", "systemd/hosted.env.example",
                "systemd/worker.env.example"}
    if not required <= actual or not any(n.startswith("wheelhouse/neuroos_agent-") and n.endswith(".whl") for n in actual):
        raise ValueError("Incomplete Floki release")
    if not re.fullmatch(r"[0-9a-f]{40}\n", (root / "REVISION").read_text(encoding="ascii")):
        raise ValueError("Invalid release revision")
    if any(n not in required and not (n.startswith("wheelhouse/") and n.count("/") == 1 and n.endswith(".whl"))
           for n in actual):
        raise ValueError("Unexpected bundle file")
    return (root / "REVISION").read_text().strip()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python verify-release.py BUNDLE")
    try:
        print("Verified release checksums:", verify(sys.argv[1]))
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
