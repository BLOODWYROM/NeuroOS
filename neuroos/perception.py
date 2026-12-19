"""Normalize legacy fusion output and compare visual observations."""
from __future__ import annotations
from difflib import SequenceMatcher
from hashlib import sha256
from PIL import Image, ImageChops, ImageStat
from .schema import Element, Observation


def normalize(label: str) -> str:
    return " ".join(label.casefold().split())


def find_target(elements: tuple[Element, ...], query: str) -> Element:
    query = normalize(query)
    if not query:
        raise ValueError("Empty target")
    exact = [e for e in elements if normalize(e.label) == query]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValueError("Multiple exact matches; choose a more specific label")
    scored = sorted(((SequenceMatcher(None, query, normalize(e.label)).ratio(), e)
                     for e in elements if e.label), key=lambda item: item[0], reverse=True)
    if not scored or scored[0][0] < 0.85 or (len(scored) > 1 and scored[0][0] - scored[1][0] < .12):
        raise ValueError("No unambiguous visual match")
    return scored[0][1]


def from_legacy(state: dict, max_items: int = 160) -> tuple[Element, ...]:
    width, height = int(state["screen_width"]), int(state["screen_height"])
    candidates = []
    # Prefer labeled GUI regions; include unmatched OCR text as separate candidates.
    for item in state["elements"] + state["unmatched_text"]:
        label = str(item.get("label") or item.get("text") or "").strip()
        if not label or len(label) > 200:
            continue
        x, y, w, h = map(int, item["bbox"])
        if min(x, y) < 0 or min(w, h) <= 0 or x + w > width or y + h > height:
            continue
        kind = item.get("type", "ocr_text")
        confidence = item.get("confidence", item.get("score", 0.5))
        if confidence > 1:
            confidence /= 100
        candidates.append((label, kind, (x, y, w, h), confidence))
    candidates.sort(key=lambda e: (e[2][2] * e[2][3], e[2][1], e[2][0]))
    output = []
    for label, kind, bbox, score in candidates:
        if any(normalize(e.label) == normalize(label) and
               abs(e.center[0] - (bbox[0] + bbox[2] // 2)) < 12 and
               abs(e.center[1] - (bbox[1] + bbox[3] // 2)) < 12 for e in output):
            continue
        identity = sha256(repr((normalize(label), bbox)).encode()).hexdigest()[:14]
        output.append(Element(identity, label, kind, bbox, max(0.0, min(1.0, score))))
        if len(output) >= max_items:
            break
    return tuple(output)


def screenshot_difference(left: Image.Image, right: Image.Image) -> float:
    """Mean normalized visual difference on a small grayscale image."""
    if left.size != right.size:
        return 1.0
    a, b = (image.convert("L").resize((160, 100)) for image in (left, right))
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0] / 255


def fingerprint(obs: Observation) -> str:
    return sha256(obs.image.convert("RGB").tobytes()).hexdigest()


def screen_point(element: Element, image_size: tuple[int, int],
                 screen_size: tuple[int, int]) -> tuple[int, int]:
    """Map screenshot pixels to logical desktop coordinates (Retina safe)."""
    iw, ih = image_size
    sw, sh = screen_size
    x, y = element.center
    if min(iw, ih, sw, sh) <= 0 or not (0 <= x < iw and 0 <= y < ih):
        raise ValueError("Target is outside the primary screen")
    return min(sw - 1, int(x * sw / iw)), min(sh - 1, int(y * sh / ih))
