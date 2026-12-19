"""User-installed macOS status bar companion; no background microphone or agent."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import plistlib
import shlex
import subprocess
import sys
import tempfile
import time

from . import __version__

APP_NAME = "NeuroOS Menu Bar.app"
BUNDLE_ID = "com.neuroos.menubar"
DEFAULT_PORT = 8767


def workspace_id() -> str:
    """Identify the installation without publishing its absolute filesystem path."""
    return hashlib.sha256(os.fsencode(Path.cwd().resolve())).hexdigest()


def dashboard_running(port: int) -> bool:
    if not 1 <= port <= 65535:
        raise ValueError("Choose a port between 1 and 65535.")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/api/launcher")
        response = conn.getresponse()
        if response.status == 200:
            value = json.loads(response.read(2048))
            if value == {"product": "NeuroOS", "workspace": workspace_id()}:
                return True
    except ConnectionRefusedError:
        return False
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    raise RuntimeError(
        f"Port {port} is occupied by another or older service. "
        "Stop the old dashboard yourself, then click NeuroOS again."
    )


def open_running_dashboard(port: int) -> bool:
    if not dashboard_running(port):
        return False
    try:
        subprocess.run(["/usr/bin/open", f"http://127.0.0.1:{port}"], check=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("Could not open the dashboard in your browser.") from exc
    return True


def open_dashboard(port: int) -> None:
    """Invoked in Terminal, preserving the existing setup and permission host."""
    if open_running_dashboard(port):
        return
    import fcntl
    from .onboarding import launch

    state = Path("memory")
    state.mkdir(exist_ok=True)
    # Hold a local startup lock until the launcher exits, so two icon clicks
    # cannot start competing agents or Ollama processes.
    with (state / ".menubar.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("NeuroOS is already starting. Look for its Terminal window.")
            return
        if not open_running_dashboard(port):
            launch(port)


def scripts(workspace: Path, python: Path, port: int) -> tuple[str, str]:
    directory = shlex.quote(str(workspace))
    # Do not resolve the Python executable symlink: this is the existing venv.
    command = shlex.quote(str(python))
    app = f"""#!/bin/bash
set -eu
umask 077
mkdir -p "$HOME/Library/Logs"
exec >> "$HOME/Library/Logs/NeuroOS-menu-bar.log" 2>&1
cd {directory}
CONTENTS="$(cd "$(dirname "$0")/.." && pwd)"
exec {command} -m neuroos menubar --run --port {port} --launcher "$CONTENTS/Resources/launch.command"
"""
    launch = f"""#!/bin/bash
cd {directory} || exit 1
# Run in the same Terminal host and workspace as normal NeuroOS.
{command} -m neuroos menubar --open-dashboard --port {port}
status=$?
if [ "$status" -ne 0 ]; then
    printf '\\nNeuroOS could not start (exit %s).\\n' "$status"
    read -r -p "Press Enter to close. " _
fi
exit "$status"
"""
    return app, launch


def create_app(home: Path, workspace: Path, python: Path, port: int) -> Path:
    """Build a local .app bundle without installing another copy of NeuroOS."""
    if not 1 <= port <= 65535:
        raise ValueError("Choose a port between 1 and 65535.")
    if not workspace.is_dir() or not python.is_file():
        raise ValueError("The existing NeuroOS workspace or Python is missing.")
    applications = home / "Applications"
    applications.mkdir(parents=True, exist_ok=True)
    destination = applications / APP_NAME
    app_script, launch_script = scripts(workspace, python, port)
    if destination.exists() or destination.is_symlink():
        # Reuse only this install with the same workspace and interpreter.
        if (not destination.is_symlink()
            and (destination / "Contents/MacOS/NeuroOSMenuBar").is_file()
            and (destination / "Contents/Resources/launch.command").is_file()
            and (destination / "Contents/MacOS/NeuroOSMenuBar").read_text() == app_script
            and (destination / "Contents/Resources/launch.command").read_text() == launch_script):
            return destination
        raise ValueError(f"{destination} already exists for another setup. Move it to Trash yourself and retry.")
    with tempfile.TemporaryDirectory(prefix=".neuroos-menubar-", dir=applications) as temp:
        bundle = Path(temp) / APP_NAME
        macos = bundle / "Contents/MacOS"
        resources = bundle / "Contents/Resources"
        macos.mkdir(parents=True)
        resources.mkdir()
        with (bundle / "Contents/Info.plist").open("wb") as stream:
            plistlib.dump({
                "CFBundleName": "NeuroOS Menu Bar",
                "CFBundleDisplayName": "NeuroOS Menu Bar",
                "CFBundleIdentifier": BUNDLE_ID,
                "CFBundleExecutable": "NeuroOSMenuBar",
                "CFBundleInfoDictionaryVersion": "6.0",
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": __version__,
                "CFBundleVersion": __version__,
                "LSUIElement": True,
                "NSHighResolutionCapable": True,
            }, stream)
        for path, content in [(macos / "NeuroOSMenuBar", app_script),
                              (resources / "launch.command", launch_script)]:
            path.write_text(content, encoding="utf-8")
            path.chmod(0o700)
        bundle.rename(destination)
    return destination


def install(port: int) -> None:
    if sys.platform != "darwin":
        raise ValueError("The menu bar companion is available on macOS only.")
    try:
        import AppKit  # noqa: F401
    except ImportError as exc:
        raise RuntimeError("Install pyobjc-framework-Cocoa in your existing venv first.") from exc
    bundle = create_app(Path.home(), Path.cwd(), Path(sys.executable), port)
    print(f"Installed: {bundle}")
    print("Click the waveform in the menu bar to open NeuroOS. Right-click for Quit.")
    try:
        subprocess.run(["/usr/bin/open", str(bundle)], check=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"Could not open {bundle}. Try opening it in Finder.") from exc


def run_menu(port: int, launcher: Path) -> None:
    if sys.platform != "darwin":
        raise ValueError("The menu bar companion is available on macOS only.")
    import AppKit as A
    from Foundation import NSObject

    if not launcher.is_file():
        raise ValueError("Menu bar launcher missing; reinstall the companion.")

    class MenuController(NSObject):
        def showError_(self, message):
            alert = A.NSAlert.alloc().init()
            alert.setMessageText_("NeuroOS")
            alert.setInformativeText_(str(message))
            alert.addButtonWithTitle_("OK")
            alert.runModal()

        def openDashboard_(self, sender):
            try:
                if open_running_dashboard(port):
                    return
                if time.monotonic() - self.last_start < 3:
                    return
                self.last_start = time.monotonic()
                subprocess.run(["/usr/bin/open", "-a", "Terminal", str(launcher)], check=True)
            except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
                self.showError_(str(exc))

        def clicked_(self, sender):
            event = A.NSApplication.sharedApplication().currentEvent()
            if event is not None and event.type() == A.NSEventTypeRightMouseUp:
                # A transient menu: leaving statusItem.menu unset preserves
                # direct single left-click behavior.
                if hasattr(self.status_item, "popUpStatusItemMenu_"):
                    self.status_item.popUpStatusItemMenu_(self.menu)
                else:
                    self.menu.popUpMenuPositioningItem_atLocation_inView_(
                        None, A.NSMakePoint(0, 0), sender)
                return
            self.openDashboard_(sender)

        def quitMenu_(self, sender):
            A.NSApplication.sharedApplication().terminate_(sender)

    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
    controller = MenuController.alloc().init()
    controller.last_start = float("-inf")
    controller.status_item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
    button = controller.status_item.button()
    image = None
    if hasattr(A.NSImage, "imageWithSystemSymbolName_accessibilityDescription_"):
        image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("waveform", "NeuroOS")
    if image is not None:
        image.setTemplate_(True)
        button.setImage_(image)
    else:
        button.setTitle_("N")
    button.setToolTip_("NeuroOS — click to open; right-click for options")
    button.setTarget_(controller)
    button.setAction_("clicked:")
    button.sendActionOn_(A.NSEventMaskLeftMouseUp | A.NSEventMaskRightMouseUp)
    controller.menu = A.NSMenu.alloc().init()
    for title, action in [("Open NeuroOS", "openDashboard:"),
                          ("Quit Menu Bar Icon", "quitMenu:")]:
        item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
        item.setTarget_(controller)
        controller.menu.addItem_(item)
    app.run()
