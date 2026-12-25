"""Cooperative, nonblocking maintenance locks for Floki POSIX entrypoints."""
from contextlib import contextmanager, ExitStack
import os
import re
import stat
from pathlib import Path


@contextmanager
def maintenance_lock(root, *, exclusive=False):
    import fcntl
    root = Path(root).expanduser().resolve()
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(root / ".maintenance.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Maintenance lock is not a regular file")
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Floki services or maintenance are active; stop them before continuing") from exc
        yield root
    finally:
        os.close(fd)


@contextmanager
def service_guard(root):
    """Tenant workers also guard their shared identity root for offline backups."""
    path = Path(root).expanduser().resolve()
    with ExitStack() as stack:
        if (path.name == "work" and re.fullmatch(r"[0-9a-f]{32}", path.parent.name)
                and path.parent.parent.name == "tenants"):
            stack.enter_context(maintenance_lock(path.parent.parent.parent))
        yield stack.enter_context(maintenance_lock(path))
