"""Non-mutating macOS readiness checks for the real desktop adapter."""
from __future__ import annotations
import importlib.util
import json
import os
import platform
import shutil
import sys
import time

from .planners import LocalModelPlanner


def permissions() -> dict[str, bool | None]:
    """Return macOS permission status where the installed bridge supports it."""
    if sys.platform != "darwin":
        return {"screen_recording": None, "accessibility": None}
    result = {"screen_recording": None, "accessibility": None}
    try:
        import Quartz
        call = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
        if call:
            result["screen_recording"] = bool(call())
        call = getattr(Quartz, "AXIsProcessTrusted", None)
        if call:
            result["accessibility"] = bool(call())
    except (ImportError, OSError):
        pass
    if result["accessibility"] is None:
        try:
            from ApplicationServices import AXIsProcessTrusted
            result["accessibility"] = bool(AXIsProcessTrusted())
        except (ImportError, OSError):
            pass
    return result


def accessibility_report(*, request: bool = False) -> dict:
    """Query the exact process and bridge used for native in-app control."""
    from . import __version__
    value = {"version": __version__, "pid": os.getpid(),
             "launcher": "menu bar" if os.environ.get("NEUROOS_LAUNCHER") == "menubar" else "Terminal / external",
             "accessibility": None, "bridge": False}
    if sys.platform == "darwin":
        try:
            import ApplicationServices as ax
            value["bridge"] = True
            value["accessibility"] = bool(ax.AXIsProcessTrusted())
            if request and not value["accessibility"]:
                ax.AXIsProcessTrustedWithOptions({ax.kAXTrustedCheckOptionPrompt: True})
                value["accessibility"] = bool(ax.AXIsProcessTrusted())
        except (ImportError, AttributeError, OSError, TypeError):
            pass
    return value


def check_access(*, request: bool = False) -> int:
    value = accessibility_report(request=request)
    print(json.dumps({**value, "python": sys.executable}, indent=2))
    if not value["bridge"]:
        print("Accessibility bridge unavailable. On macOS, install pyobjc-framework-ApplicationServices in this environment.")
    elif value["accessibility"] is True:
        print("Accessibility: GRANTED for this Python process. Start NeuroOS from this same Terminal.")
    else:
        print("Accessibility: NOT GRANTED for this Python process. In Privacy & Security > Accessibility, enable the app shown in the macOS prompt, then fully quit and reopen it.")
    return 0 if value["accessibility"] is True else 1


def require_permissions() -> None:
    status = permissions()
    if status["screen_recording"] is False:
        raise RuntimeError("Screen Recording permission is missing; grant Terminal access and relaunch it")
    if status["accessibility"] is False:
        raise RuntimeError("Accessibility permission is missing; grant Terminal access and relaunch it")


def report(model: str | None = None, capture: bool = False) -> tuple[dict, bool]:
    names = ("PIL", "numpy", "cv2", "mss", "pytesseract", "pyautogui", "AppKit", "Quartz")
    modules = {name: importlib.util.find_spec(name) is not None for name in names}
    data = {"platform": platform.system(), "architecture": platform.machine(), "python": platform.python_version(),
            "dependencies": modules, "tesseract": bool(shutil.which("tesseract")), "permissions": permissions()}
    ready = (sys.platform == "darwin" and all(modules.values()) and data["tesseract"]
             and all(p is not False for p in data["permissions"].values()))
    if model:
        try:
            LocalModelPlanner(model).check_installed()
            data["local_model"] = {"name": model, "installed": True}
        except (OSError, ValueError, RuntimeError) as exc:
            data["local_model"] = {"name": model, "installed": False, "error": str(exc)}
            ready = False
    if capture:
        if not ready:
            data["capture"] = {"ok": False, "error": "Resolve readiness issues first"}
        else:
            try:
                from .backends import NativeBackend
                print("Focus a harmless app within five seconds; no input will be sent.", file=sys.stderr)
                time.sleep(5)
                observation = NativeBackend().observe()
                data["capture"] = {"ok": True, "size": list(observation.image.size),
                                   "detected_targets": len(observation.elements),
                                   "latency_ms": round(observation.latency_ms, 1)}
                # Do not print, persist or transmit captured screen content.
            except Exception as exc:
                data["capture"] = {"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:180]}
                ready = False
    return data, ready


def run(model: str | None, capture: bool) -> int:
    data, ready = report(model, capture)
    print(json.dumps(data, indent=2))
    print("READY for a supervised test" if ready else "NOT READY — resolve the reported issues")
    if ready and None in data["permissions"].values():
        print("Some permission checks are unavailable; macOS may still prompt for access.")
    return 0 if ready else 1
