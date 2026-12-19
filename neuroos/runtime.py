"""Closed-loop state machine with bounded recovery and explicit approval."""
from __future__ import annotations
import time
import uuid
from .memory import Memory
from .planners import PlanningContext
from .policy import Policy
from .schema import Action, ActionKind, Observation


class Agent:
    TERMINAL = {"completed", "reported_done", "failed", "stopped"}

    def __init__(self, backend, planner, memory: Memory, max_steps: int = 15, max_recovery: int = 2):
        if not 1 <= max_steps <= 50 or not 0 <= max_recovery <= 5:
            raise ValueError("Invalid execution budget")
        self.backend, self.planner, self.memory = backend, planner, memory
        self.max_steps, self.max_recovery = max_steps, max_recovery
        self.policy = Policy()
        self.status = "idle"
        self.run_id = None
        self.goal = ""
        self.steps = 0
        self.recoveries = 0
        self.feedback = ""
        self.timeline: list[dict] = []
        self.pending: Action | None = None
        self.observation: Observation | None = None

    def start(self, goal: str) -> None:
        if self.status not in self.TERMINAL | {"idle"}:
            raise RuntimeError("Stop the active run before starting another")
        goal = goal.strip()
        if not goal or len(goal) > 1100:
            raise ValueError("Enter a goal of 1–1100 characters")
        self.run_id = uuid.uuid4().hex[:12]
        self.goal = goal
        self.status = "running"
        self.steps = self.recoveries = 0
        self.pending = self.observation = None
        self.feedback = ""
        self.timeline = []
        self.memory.begin(self.run_id, self.backend.mode)
        self._log("run", "started", "Goal accepted")
        try:
            self.observation = self.backend.observe()
        except Exception as exc:
            self._end("failed", f"Observation failed: {type(exc).__name__}")

    def _log(self, kind: str, outcome: str, message: str, latency_ms: float = 0) -> None:
        self.timeline.append({"sequence": len(self.timeline)+1, "kind": kind,
                              "outcome": outcome, "message": message, "ms": round(latency_ms, 1)})
        # Persist only structured outcomes. Never persist model reasoning, goal, screen text or inputs.
        self.memory.event(self.run_id, kind, outcome, latency_ms)

    def _end(self, status: str, message: str) -> None:
        if self.status in self.TERMINAL:
            return
        self.pending = None
        self.status = status
        self._log("run", status, message)
        self.memory.end(self.run_id, status)

    def stop(self) -> None:
        if self.status in ("running", "awaiting_approval"):
            self._end("stopped", "Stopped by user")

    def _recover(self, kind: str, reason: str) -> None:
        self._log(kind, "retry", reason)
        self.feedback = reason
        self.recoveries += 1
        self.pending = None
        self.status = "running"
        if self.recoveries > self.max_recovery:
            self._end("failed", "Recovery budget exhausted")
        else:
            try:
                self.observation = self.backend.observe()
            except Exception as exc:
                self._end("failed", f"Re-observation failed: {type(exc).__name__}")

    def step(self) -> None:
        if self.status != "running":
            return
        if self.steps >= self.max_steps:
            self._end("failed", "Step budget exhausted")
            return
        start = time.perf_counter()
        try:
            self.observation = self.backend.observe()
            ctx = PlanningContext(self.goal, self.observation, tuple(self.timeline), self.feedback,
                                  self.memory.recall(self.backend.mode))
            proposed = self.planner.next_action(ctx)
            self.policy.validate(proposed, self.observation)
        except Exception as exc:
            self._recover("plan", f"Planning rejected: {str(exc)[:160]}")
            return
        self.steps += 1
        self._log("plan", "proposed", proposed.reason or proposed.kind.value, (time.perf_counter()-start)*1000)
        if proposed.kind == ActionKind.STOP:
            self._end("stopped", proposed.reason or "Planner requested a safe stop")
            return
        if proposed.kind == ActionKind.FINISH:
            verified = not self.backend.live and self.planner.name == "Deterministic baseline"
            self._end("completed" if verified else "reported_done",
                      proposed.reason or "Planner reported completion; inspect the result")
            return
        self.pending = proposed
        if self.policy.needs_approval(proposed, live=self.backend.live):
            self.status = "awaiting_approval"
            self._log(proposed.kind.value, "approval", "Physical input requires approval")
        else:
            self._execute()

    def approve(self, allowed: bool) -> None:
        if self.status != "awaiting_approval" or self.pending is None:
            raise RuntimeError("No pending action to approve")
        if not allowed:
            self._end("stopped", "User declined physical input")
            return
        self.status = "running"
        self._log(self.pending.kind.value, "approved", "User approved the proposed action")
        self._execute()

    def _execute(self) -> None:
        action = self.pending
        if action is None or self.observation is None:
            self._end("failed", "No authorized action")
            return
        self.pending = None
        start = time.perf_counter()
        try:
            self.policy.validate(action, self.observation)
            result = self.backend.execute(action, self.observation)
        except Exception as exc:
            # Do not retry after an uncertain dispatch.
            self._end("failed", f"Execution stopped: {type(exc).__name__}; check the desktop")
            return
        if result.retryable and not result.success:
            self._recover(action.kind.value, result.message)
            return
        self._log(action.kind.value, "success" if result.success else "failed", result.message,
                  (time.perf_counter()-start)*1000)
        if not result.success:
            self._end("failed", "Action failed; no automatic repeat of potentially mutating input")
            return
        self.feedback = result.message
        self.recoveries = 0
        try:
            self.observation = self.backend.observe()
        except Exception as exc:
            self._end("failed", f"Post-action observation failed: {type(exc).__name__}")

    def state(self) -> dict:
        observation = self.observation
        return {"id": self.run_id, "goal": self.goal, "status": self.status,
                "mode": self.backend.mode, "planner": self.planner.name, "steps": self.steps,
                "max_steps": self.max_steps, "recoveries": self.recoveries,
                "pending": self.pending.public() if self.pending else None,
                "elements": [e.public() for e in observation.elements] if observation else [],
                "image_size": list(observation.image.size) if observation else None,
                "perception_ms": round(observation.latency_ms, 1) if observation else 0,
                "timeline": self.timeline[-100:], "memory": self.memory.summary()}
