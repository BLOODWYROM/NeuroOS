"""Typed contracts shared by perception, planning and execution."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActionKind(str, Enum):
    CLICK = "click"
    MOVE = "move"
    TYPE = "type"
    PRESS = "press"
    WAIT = "wait"
    FINISH = "finish"
    STOP = "stop"


@dataclass(frozen=True)
class Element:
    id: str
    label: str
    kind: str
    bbox: tuple[int, int, int, int]
    confidence: float = 1.0

    @property
    def center(self) -> tuple[int, int]:
        x, y, w, h = self.bbox
        return x + w // 2, y + h // 2

    def public(self) -> dict:
        return {"id": self.id, "label": self.label, "kind": self.kind,
                "bbox": list(self.bbox), "confidence": round(self.confidence, 2)}


@dataclass(frozen=True)
class Observation:
    image: Any
    elements: tuple[Element, ...]
    metadata: dict[str, Any] = field(default_factory=dict)
    latency_ms: float = 0.0

    def target(self, element_id: str) -> Element:
        matches = [e for e in self.elements if e.id == element_id]
        if len(matches) != 1:
            raise ValueError("Target is absent or ambiguous in current observation")
        return matches[0]


@dataclass(frozen=True)
class Action:
    kind: ActionKind
    target: str = ""
    text: str = ""
    key: str = ""
    seconds: float = 0.0
    reason: str = ""

    @classmethod
    def from_dict(cls, raw: dict) -> Action:
        if not isinstance(raw, dict) or set(raw) - {"kind", "target", "text", "key", "seconds", "reason"}:
            raise ValueError("Invalid action schema")
        for name in ("kind", "target", "text", "key", "reason"):
            if name in raw and not isinstance(raw[name], str):
                raise ValueError(f"{name} must be a string")
        seconds = raw.get("seconds", 0.0)
        if type(seconds) not in (int, float):
            raise ValueError("seconds must be numeric")
        return cls(ActionKind(raw["kind"]), raw.get("target", ""), raw.get("text", ""),
                   raw.get("key", ""), float(seconds), raw.get("reason", ""))

    def public(self) -> dict:
        return {"kind": self.kind.value, "target": self.target, "text": self.text,
                "key": self.key, "seconds": self.seconds, "reason": self.reason}


@dataclass(frozen=True)
class Result:
    success: bool
    message: str
    verified: bool = False
    retryable: bool = False
