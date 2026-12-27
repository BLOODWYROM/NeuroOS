"""Process inside the disposable systemd worker mount test."""
import errno
import fcntl
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    root = Path(sys.argv[1])
    if os.getuid() == 0:
        raise RuntimeError("Worker probe must run without privileges")
    identity = root / "identity.sqlite3"
    identity.read_bytes()
    try:
        with identity.open("r+b"):
            raise RuntimeError("Identity must be read-only")
    except OSError as exc:
        if exc.errno != errno.EROFS:
            raise
    if set(p.name for p in (root / "tenants").iterdir()) != {"one"}:
        raise RuntimeError("Unexpected tenant visibility")
    with (root / ".maintenance.lock").open("r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        (root / "tenants/one/work/receipt").write_text("verified")
