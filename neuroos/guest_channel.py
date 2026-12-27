"""Bounded, cancellable JSON transport for attached isolated guests."""
import json
import os
import selectors
import subprocess
import time

MAX_LINE = 4_000_000


class GuestChannel:
    def _wait(self, fd, event, deadline):
        with selectors.DefaultSelector() as selector:
            selector.register(fd, event)
            while time.monotonic() < deadline:
                if self.cancelled():
                    raise RuntimeError("Guest request cancelled")
                if selector.select(timeout=min(.2,max(0,deadline-time.monotonic()))):
                    return
        raise RuntimeError("Guest request timeout")

    def _read(self, deadline):
        fd = self.process.stdout.fileno()
        while True:
            at = self.buffer.find(b"\n")
            if at >= 0:
                line = bytes(self.buffer[:at]); del self.buffer[:at+1]
                result = json.loads(line)
                if not isinstance(result, dict):
                    raise ValueError("Invalid guest protocol frame")
                return result
            if len(self.buffer) >= MAX_LINE:
                raise ValueError("Guest protocol frame exceeds limit")
            self._wait(fd, selectors.EVENT_READ, deadline)
            chunk = os.read(fd, 65536)
            if not chunk:
                raise RuntimeError("Isolated guest disconnected")
            self.buffer.extend(chunk)

    def _write(self, value, deadline):
        payload = json.dumps(value, ensure_ascii=False).encode()+b"\n"
        if len(payload) > MAX_LINE:
            raise ValueError("Guest frame exceeds limit")
        fd = self.process.stdin.fileno()
        offset = 0
        while offset < len(payload):
            self._wait(fd, selectors.EVENT_WRITE, deadline)
            try:
                offset += os.write(fd, payload[offset:offset+65536])
            except BlockingIOError:
                continue

    def close(self):
        process = self.process
        self.process = None
        if process is not None:
            if process.poll() is None:
                process.kill()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            if process.stdin:
                process.stdin.close()
            if process.stdout:
                process.stdout.close()
        if self.marker is not None:
            self.sandbox._remove(self.name)
            self.marker.unlink()
            self.marker = None
