"""Bounded subprocess for passive Office and PDF processing."""
import os
import subprocess
import sys
import threading


def run_document(code, data, *, timeout, memory_mib, args=()):
    command = [sys.executable, "-I", "-X", "utf8", "-c", code, *args]
    env = {"PATH": os.defpath, "HOME": "/nonexistent"}
    if sys.platform != "darwin":
        # On Linux the child sets a kernel address-space limit before parsing.
        return subprocess.run(command, input=data, capture_output=True, timeout=timeout, env=env)
    # macOS reserves large virtual mappings. Monitor actual resident bytes
    # independently of the child, including time spent in native libraries.
    return _watch(command, data, env, timeout, memory_mib * 1024 * 1024)


def _watch(command, data, env, timeout, limit):
    try:
        import psutil
    except ImportError as exc:
        raise ValueError("Document processing needs the memory monitor") from exc
    stopped = threading.Event()
    errors = []
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=env) as child:
        def monitor():
            try:
                process = psutil.Process(child.pid)
                while not stopped.is_set():
                    if process.memory_info().rss > limit:
                        errors.append("Document processing exceeded the memory limit")
                        break
                    stopped.wait(.02)
            except psutil.NoSuchProcess:
                return
            except Exception:
                errors.append("Document memory monitoring unavailable")
            if errors:
                child.kill()

        watcher = threading.Thread(target=monitor, daemon=True)
        try:
            watcher.start()
            output, _ = child.communicate(data, timeout=timeout)
        finally:
            stopped.set()
            if child.poll() is None:
                child.kill()
                child.wait()
            if watcher.ident is not None:
                watcher.join()
        if errors:
            raise ValueError(errors[0])
        return subprocess.CompletedProcess(command, child.returncode, output)
