"""Opt-in native dashboard controller with asynchronous review/approval cycles."""
from __future__ import annotations
import io
import math
import secrets
import threading
import time

from .memory import Memory
from .runtime import Agent


class LiveController:
    """Only the worker thread may mutate the agent while a job is in progress.

    The browser reads an immutable preview snapshot, not the live desktop.
    Never capture or dispatch while merely polling the dashboard.
    """
    def __init__(self, memory_path: str, backend, planner, *, delay: float = 5.0,
                 max_steps: int = 15):
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.memory = Memory(memory_path)
        self.backend, self.planner, self.max_steps = backend, planner, max_steps
        self.agent = Agent(backend, planner, self.memory, max_steps=max_steps)
        self.delay = delay
        self.busy = False
        self.phase = ""
        self.deadline = 0.0
        self.worker = None
        self.preview = b""
        self.revision = 0
        self.approval_id = None
        self.notice = ""
        if hasattr(backend, "cancel_check"):
            backend.cancel_check = self.cancel.is_set
        self.snapshot = self.agent.state()
        self._publish()

    def _publish(self):
        # Caller owns the lock; only run this when no other thread uses agent.
        self.snapshot = self.agent.state()
        observation = self.agent.observation
        self.preview = b""
        self.revision += 1
        self.snapshot["foreground_app"] = None
        if observation:
            image = observation.image.copy()
            image.thumbnail((1440, 1000))
            buffer = io.BytesIO()
            image.save(buffer, "PNG")
            self.preview = buffer.getvalue()
            self.snapshot["foreground_app"] = observation.metadata.get("frontmost", {}).get("name")
        self.approval_id = secrets.token_urlsafe(16) if self.agent.status == "awaiting_approval" else None
        if self.agent.pending and observation and self.agent.pending.target:
            self.snapshot["pending"]["visible_label"] = observation.target(self.agent.pending.target).label

    def state(self):
        with self.lock:
            return {**self.snapshot, "live": {
                "busy": self.busy, "phase": self.phase,
                "countdown": max(0, math.ceil(self.deadline-time.monotonic())) if self.busy else 0,
                "approval_id": self.approval_id, "preview_revision": self.revision,
                "preview_available": bool(self.preview), "notice": self.notice,
                "cancel_requested": self.cancel.is_set() and self.busy,
            }}

    def screen(self):
        with self.lock:
            return self.preview

    def _plan(self):
        while self.agent.status == "running" and not self.cancel.is_set():
            self.agent.step()

    def _launch(self, phase, work):
        if self.busy:
            raise RuntimeError("A desktop operation is already in progress")
        self.cancel.clear()
        self.busy = True
        self.phase = phase
        self.notice = ""
        self.deadline = time.monotonic()+self.delay
        def task():
            try:
                # Stop during the countdown prevents the operation from beginning.
                if not self.cancel.wait(self.delay):
                    work()
                    self._plan()
                if self.cancel.is_set():
                    self.agent.stop()
                    self.notice = "Stop requested; no new action will be planned or dispatched"
            except Exception as exc:
                self.agent.stop()
                self.notice = "Desktop operation stopped: " + type(exc).__name__
            finally:
                with self.lock:
                    try:
                        self._publish()
                    except Exception:
                        self.preview = b""
                        self.approval_id = None
                        self.agent.stop()
                        self.snapshot = self.agent.state()
                        self.notice = "Could not publish desktop preview; restart the mission"
                    finally:
                        self.busy = False
                        self.phase = ""
                        self.deadline = 0.0
        self.worker = threading.Thread(target=task, daemon=True, name="neuroos-desktop")
        self.worker.start()

    def command(self, path: str, data: dict):
        with self.lock:
            if path == "/api/stop":
                if data:
                    raise ValueError("No arguments expected")
                if self.busy:
                    self.cancel.set()
                else:
                    self.agent.stop()
                    self._publish()
                return self.state()
            if self.busy:
                raise RuntimeError("Wait for the current operation or press Stop")
            if path == "/api/start":
                if set(data) != {"goal"} or not isinstance(data["goal"], str):
                    raise ValueError("A text goal is required")
                goal = data["goal"].strip()
                if not goal or len(goal) > 1100:
                    raise ValueError("Enter a goal of 1–1100 characters")
                if self.agent.status not in self.agent.TERMINAL | {"idle"}:
                    raise RuntimeError("Stop the current mission first")
                self.preview = b""
                self.revision += 1
                self.approval_id = None
                self._launch("capture", lambda: self.agent.start(goal))
            elif path == "/api/approve":
                if (set(data) != {"approval_id", "allowed"} or
                    type(data["allowed"]) is not bool or not isinstance(data["approval_id"], str)):
                    raise ValueError("Provide the exact action approval and decision")
                if (not self.approval_id or self.agent.status != "awaiting_approval" or
                    not secrets.compare_digest(data["approval_id"], self.approval_id)):
                    raise ValueError("Action approval expired; review the current proposal")
                self.approval_id = None
                if not data["allowed"]:
                    self.agent.approve(False)
                    self._publish()
                else:
                    self._launch("dispatch", lambda: self.agent.approve(True))
            elif path == "/api/reset":
                if data:
                    raise ValueError("No arguments expected")
                self.agent.stop()
                self.agent = Agent(self.backend, self.planner, self.memory, max_steps=self.max_steps)
                self.notice = ""
                self._publish()
            else:
                raise ValueError("Native missions plan automatically; only start, approve, stop and reset are available")
            return self.state()

    def close(self):
        with self.lock:
            self.cancel.set()
            worker = self.worker
        if worker:
            worker.join(timeout=70)
        with self.lock:
            if not self.busy:
                self.agent.stop()
                self.memory.close()
