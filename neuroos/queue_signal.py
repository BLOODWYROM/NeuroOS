"""Best-effort local wakeups. Only SQLite can admit or claim work."""
from contextlib import contextmanager
import os
import selectors
import stat


def _open(path, mode):
    if not stat.S_ISFIFO(path.lstat().st_mode):
        raise OSError("Unexpected queue signal file")
    fd = os.open(path, mode | os.O_NONBLOCK | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if not stat.S_ISFIFO(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise OSError("Unsafe queue signal file")
    return fd


def notify(root):
    """Send a single byte after commit. Never block a producer or retry a write."""
    try:
        writer = _open(root / "queue.fifo", os.O_WRONLY)
        try:
            os.write(writer, b"+")
        finally:
            os.close(writer)
    except OSError:
        pass  # Offline worker, full pipe or unavailable FIFO. The queue is durable.


@contextmanager
def listener(root, stop):
    """Called under the worker lock. Keep a periodic sweep for schedules and recovery."""
    path = root / "queue.fifo"
    reader = writer = poller = None
    try:
        try:
            try:
                os.mkfifo(path, 0o600)
            except FileExistsError:
                pass
            reader = _open(path, os.O_RDONLY)
            writer = _open(path, os.O_WRONLY)  # Avoid EOF between producers.
            poller = selectors.DefaultSelector()
            poller.register(reader, selectors.EVENT_READ)
        except (OSError, AttributeError):
            yield lambda: stop.wait(.25)
            return

        def wait():
            if not stop.is_set() and poller.select(.25):
                try:
                    os.read(reader, 4096)
                except BlockingIOError:
                    pass
        yield wait
    finally:
        if poller is not None:
            poller.close()
        for fd in (writer, reader):
            if fd is not None:
                os.close(fd)
