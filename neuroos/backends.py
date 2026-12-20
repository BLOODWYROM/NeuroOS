"""Virtual desktop and opt-in native desktop adapters."""
from __future__ import annotations
import ast
import math
import time
from PIL import Image, ImageDraw, ImageFont

from .perception import from_legacy, screen_point, screenshot_difference
from .schema import Action, ActionKind, Element, Observation, Result


def evaluate(expression: str) -> str:
    # An arithmetic evaluator, not Python eval. Bound the expression and intermediate values.
    if len(expression) > 80 or not expression.strip():
        raise ValueError("Enter an arithmetic expression up to 80 characters")
    tree = ast.parse(expression, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 40:
        raise ValueError("Expression too complex")
    def solve(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = node.value
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = solve(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        elif isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            a, b = solve(node.left), solve(node.right)
            if isinstance(node.op, ast.Add):
                value = a + b
            elif isinstance(node.op, ast.Sub):
                value = a - b
            elif isinstance(node.op, ast.Mult):
                value = a * b
            else:
                value = a / b
        else:
            raise ValueError("Only numbers, parentheses, +, -, *, / are supported")
        if not math.isfinite(value) or abs(value) > 1e12:
            raise ValueError("Numeric result is out of range")
        return value
    value = solve(tree.body)
    return f"{value:.10g}"


def _font(size: int, bold: bool = False):
    for name in (("DejaVuSans-Bold.ttf", "Arial Bold.ttf") if bold else ("DejaVuSans.ttf", "Arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


class DemoBackend:
    live = False
    mode = "demo"

    def __init__(self):
        self.app = "Home"
        self.focus = False
        self.note = ""
        self.saved = None
        self.expression = ""
        self.answer = None
        self.editing = False
        self.pointer = None

    def observe(self) -> Observation:
        start = time.perf_counter()
        image = Image.new("RGB", (1000, 620), "#0b1324")
        draw = ImageDraw.Draw(image)
        # Soft desktop wallpaper and a virtual workspace; no native OS is controlled.
        for y in range(620):
            t = y / 620
            draw.line((0, y, 1000, y), fill=(int(12 + 7*t), int(21 + 26*t), int(40 + 28*t)))
        draw.rectangle((0, 0, 1000, 52), fill="#111d30")
        draw.text((26, 14), "NEURO DESKTOP", font=_font(17, True), fill="#f0f4fc")
        draw.text((820, 17), "Sandbox / local", font=_font(14), fill="#90b8cd")
        elements = []
        def box(id_, label, kind, bbox, fill="#1c304a", text="#f2f6fc", size=19):
            x,y,w,h = bbox
            draw.rounded_rectangle((x,y,x+w,y+h), radius=13, fill=fill, outline="#45617d", width=2)
            draw.text((x+16,y+12), label, font=_font(size, kind=="button"), fill=text)
            elements.append(Element(id_, label, kind, bbox))
        box("home", "Home", "button", (24, 74, 126, 51))
        box("notes", "Notes", "button", (24, 137, 126, 51))
        box("calculator", "Calculator", "button", (24, 200, 126, 51), size=15)
        box("settings", "Settings", "button", (24, 263, 126, 51))
        draw.rounded_rectangle((172, 74, 976, 596), radius=20, fill="#142036", outline="#3c526c", width=2)
        draw.text((204, 108), self.app, font=_font(30, True), fill="#ecf4fd")
        if self.app == "Home":
            draw.text((204, 177), "Your virtual workspace", font=_font(21), fill="#c6d7ec")
            draw.text((204, 216), "Open an app to begin.", font=_font(17), fill="#8faac4")
            box("open_notes", "Open Notes", "button", (204, 279, 220, 62))
            box("open_calc", "Open Calculator", "button", (204, 357, 220, 62))
            box("open_settings", "Open Settings", "button", (204, 435, 220, 62))
        elif self.app == "Notes":
            box("editor", "Note editor", "input", (204, 178, 735, 285), "#0b172b")
            import textwrap
            for i, line in enumerate(textwrap.wrap(self.note, width=55)[:7]):
                draw.text((222, 236+26*i), line, font=_font(20), fill="#dfe9f5")
            box("save_note", "Save note", "button", (204, 486, 180, 61), "#155d67")
            if self.saved is not None:
                draw.text((412, 506), "Saved" if self.saved == self.note else "Unsaved edits",
                          font=_font(17), fill="#7bf1c6")
        elif self.app == "Calculator":
            box("expression", "Expression", "input", (204, 180, 735, 105), "#0b172b")
            draw.text((220, 228), self.expression[:60], font=_font(24), fill="#cde5ff")
            box("equals", "Calculate", "button", (204, 311, 180, 60), "#155d67")
            draw.text((204, 410), f"Result: {self.answer if self.answer is not None else '—'}",
                      font=_font(30, True), fill="#7bf1c6")
        else:
            draw.text((204, 185), "Reduce interruptions and distractions", font=_font(18), fill="#b3c7dd")
            box("focus", "Focus mode: " + ("ON" if self.focus else "OFF"),
                "button", (204, 246, 280, 61), "#155d67" if self.focus else "#1c304a")
        if self.pointer:
            x, y = self.pointer
            draw.ellipse((x-5,y-5,x+5,y+5), fill="#f5c66f")
        meta = {"app": self.app, "focus": self.focus, "note": self.note,
                "saved": self.saved, "editing": self.editing, "expression": self.expression, "answer": self.answer}
        return Observation(image, tuple(elements), meta, (time.perf_counter()-start)*1000)

    def execute(self, action: Action, before: Observation) -> Result:
        if action.kind == ActionKind.WAIT:
            time.sleep(action.seconds)
            return Result(True, "Wait completed", True)
        if action.kind in (ActionKind.CLICK, ActionKind.MOVE):
            target = before.target(action.target)
            self.pointer = target.center
            if action.kind == ActionKind.MOVE:
                return Result(True, "Virtual pointer moved", True)
            apps = {"home":"Home", "notes":"Notes", "open_notes":"Notes",
                    "calculator":"Calculator", "open_calc":"Calculator",
                    "settings":"Settings", "open_settings":"Settings"}
            if target.id in apps:
                self.app = apps[target.id]
                self.editing = False
            elif target.id in {"editor", "expression"}:
                self.editing = True
            elif target.id == "save_note":
                self.saved = self.note
            elif target.id == "equals":
                try:
                    self.answer = evaluate(self.expression)
                except (ValueError, SyntaxError, ArithmeticError):
                    return Result(False, "Invalid arithmetic expression")
            elif target.id == "focus":
                self.focus = not self.focus
            else:
                return Result(False, "Unsupported virtual target")
            return Result(True, "Virtual state updated", True)
        if action.kind == ActionKind.TYPE:
            if not self.editing:
                return Result(False, "No virtual input focused")
            if self.app == "Notes":
                self.note = action.text
            elif self.app == "Calculator":
                self.expression = action.text
                self.answer = None
            else:
                return Result(False, "Current app has no input")
            return Result(True, "Virtual input updated", True)
        if action.kind == ActionKind.PRESS:
            if action.key == "escape":
                self.editing = False
                return Result(True, "Virtual focus cleared", True)
            return Result(False, "Key unsupported in virtual desktop")
        return Result(False, "Unsupported backend action")


class NativeBackend:
    """Uses the user's original Day 1–4 OCR and GUI fusion pipeline.

    Primary-display support only. Do not instantiate until live mode is requested.
    """
    live = True
    mode = "desktop"

    def __init__(self):
        try:
            import sys
            if sys.platform != "darwin":
                raise RuntimeError("Native backend is currently supported on macOS only")
            from .diagnostics import require_permissions
            require_permissions()
            import pyautogui
            from AppKit import NSWorkspace
            from perception.perception_fusion import PerceptionFusion
            import numpy
            self.pg, self.np = pyautogui, numpy
            self.workspace = NSWorkspace.sharedWorkspace()
            self.fusion = PerceptionFusion()
        except (ImportError, OSError) as exc:
            raise RuntimeError("Install requirements-desktop.txt and Tesseract; grant macOS permissions") from exc
        self.pg.FAILSAFE = True
        self.pg.PAUSE = .2
        self.cancel_check = lambda: False

    def frontmost(self) -> dict:
        app = self.workspace.frontmostApplication()
        if app is None:
            raise RuntimeError("No active macOS app")
        return {"name": str(app.localizedName() or "Unknown"),
                "bundle": str(app.bundleIdentifier() or ""),
                "pid": int(app.processIdentifier())}

    def observe(self) -> Observation:
        start = time.perf_counter()
        front = self.frontmost()
        image = self.pg.screenshot().convert("RGB")
        # Legacy fusion takes OpenCV BGR arrays. Screenshot and pointer share primary display.
        bgr = self.np.ascontiguousarray(self.np.asarray(image)[:, :, ::-1])
        state = self.fusion.analyze(bgr)
        if self.frontmost() != front:
            raise RuntimeError("Foreground app changed during perception; capture again")
        return Observation(image, from_legacy(state), {"frontmost": front}, (time.perf_counter()-start)*1000)

    def execute(self, action: Action, before: Observation) -> Result:
        if action.kind == ActionKind.WAIT:
            time.sleep(action.seconds)
            return Result(True, "Wait completed", True)
        # Capture again just before dispatch; do not blindly act on stale screen state.
        if self.cancel_check():
            return Result(False, "Input cancelled before dispatch")
        if before.metadata.get("frontmost") != self.frontmost():
            return Result(False, "Foreground app differs from approved preview; no input sent")
        fresh = self.observe()
        if before.metadata.get("frontmost") != fresh.metadata.get("frontmost"):
            return Result(False, "Foreground app changed; no input sent")
        if screenshot_difference(before.image, fresh.image) > .006:
            return Result(False, "Desktop changed before dispatch; no input sent", retryable=True)
        if self.cancel_check():
            return Result(False, "Input cancelled before dispatch")
        if self.frontmost() != before.metadata.get("frontmost"):
            return Result(False, "Foreground app changed; no input sent")
        if action.kind in {ActionKind.MOVE, ActionKind.CLICK}:
            try:
                old, new = before.target(action.target), fresh.target(action.target)
            except ValueError:
                return Result(False, "Target changed before dispatch; no input sent", retryable=True)
            if old.bbox != new.bbox or old.label != new.label:
                return Result(False, "Target changed before dispatch; no input sent", retryable=True)
            bx, by, bw, bh = old.bbox
            region = (bx, by, bx+bw, by+bh)
            if screenshot_difference(before.image.crop(region), fresh.image.crop(region)) > .012:
                return Result(False, "Target appearance changed; no input sent", retryable=True)
            x, y = screen_point(new, fresh.image.size, tuple(self.pg.size()))
            if self.cancel_check():
                return Result(False, "Input cancelled before dispatch")
            if self.frontmost() != before.metadata.get("frontmost"):
                return Result(False, "Foreground app changed; no input sent")
            if action.kind == ActionKind.MOVE:
                self.pg.moveTo(x, y, duration=.3)
                actual = self.pg.position()
                ok = math.hypot(actual.x-x, actual.y-y) <= 3
                return Result(ok, "Pointer position checked", ok)
            self.pg.click(x, y)
            return Result(True, "Click dispatched; effect not independently verified")
        if action.kind == ActionKind.TYPE:
            if not action.text.isascii():
                return Result(False, "Native typing currently supports ASCII only")
            # Recheck between short chunks so a stop/foreground switch limits partial input.
            for i in range(0, len(action.text), 20):
                if self.cancel_check() or self.frontmost() != before.metadata.get("frontmost"):
                    return Result(False, "Typing interrupted; inspect the app for partial text")
                self.pg.write(action.text[i:i+20], interval=.02)
            return Result(True, "Text dispatched; effect not independently verified")
        if action.kind == ActionKind.PRESS:
            self.pg.press(action.key)
            return Result(True, "Key dispatched; effect not independently verified")
        return Result(False, "Unsupported native action")


class AutomaticBackend:
    """Permission-aware native adapter for bounded automatic workflows.

    App launches and conversational replies do not need screen capture or
    synthetic input. Those capabilities are loaded only when used and only
    when macOS confirms the corresponding permission.
    """
    live = True
    mode = "desktop"

    def __init__(self):
        import sys
        if sys.platform != "darwin":
            raise RuntimeError("Native backend is currently supported on macOS only")
        try:
            from AppKit import NSWorkspace
            self.workspace = NSWorkspace.sharedWorkspace()
        except (ImportError, OSError) as exc:
            raise RuntimeError("Install requirements-desktop.txt for macOS app support") from exc
        from .diagnostics import permissions
        self.permission_status = permissions()
        self._keyboard = None
        self._fusion = None

    def frontmost(self) -> dict:
        return NativeBackend.frontmost(self)

    @property
    def pg(self):
        from .diagnostics import permissions
        if permissions()["accessibility"] is not True:
            raise PermissionError("Accessibility access is not confirmed; no synthetic keyboard input is allowed")
        if self._keyboard is None:
            try:
                import pyautogui
                pyautogui.FAILSAFE = True
                pyautogui.PAUSE = .2
                self._keyboard = pyautogui
            except (ImportError, OSError) as exc:
                raise PermissionError("Keyboard support is unavailable; install desktop dependencies") from exc
        return self._keyboard

    def observe(self) -> Observation:
        from .diagnostics import permissions
        if permissions()["screen_recording"] is not True:
            raise PermissionError("Screen Recording access is not confirmed; preview disabled")
        # Only this optional path loads vision dependencies. No capture is
        # attempted when permission is denied or the check is unavailable.
        from PIL import ImageGrab
        import numpy
        if self._fusion is None:
            from perception.perception_fusion import PerceptionFusion
            self._fusion = PerceptionFusion()
        start = time.perf_counter()
        front = self.frontmost()
        if permissions()["screen_recording"] is not True:
            raise PermissionError("Screen Recording access is not confirmed; preview disabled")
        image = ImageGrab.grab().convert("RGB")
        bgr = numpy.ascontiguousarray(numpy.asarray(image)[:, :, ::-1])
        state = self._fusion.analyze(bgr)
        if self.frontmost() != front:
            raise RuntimeError("Foreground app changed during perception")
        return Observation(image, from_legacy(state), {"frontmost":front}, (time.perf_counter()-start)*1000)
