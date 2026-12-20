"""Install the native macOS voice panel and start its bounded local runtime."""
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


def serve_background(port: int) -> None:
    """Headless startup for the native panel, without any interactive setup."""
    if dashboard_running(port):
        return
    import fcntl
    from .onboarding import launch
    state = Path("memory")
    state.mkdir(exist_ok=True)
    with (state / ".menubar.lock").open("a") as lock:
        # Another launcher may be starting. Never start a competing runtime.
        with_lock = fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.flock(lock, with_lock)
        except BlockingIOError:
            raise RuntimeError("Another NeuroOS launcher is starting; retry after it is ready.")
        if not dashboard_running(port):
            launch(port, open_browser=False, interactive=False)


NATIVE_SOURCES = tuple(Path(__file__).with_name("macos") / name
                       for name in ("VoicePanel.swift", "FlokiWake.swift"))


def compile_native(bundle: Path) -> None:
    executable = bundle / "Contents/MacOS/NeuroOSMenuBar"
    try:
        subprocess.run(["/usr/bin/xcrun", "--find", "swiftc"], check=True,
                       capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError("Install Apple Command Line Tools once with xcode-select --install, then rerun neuroos menubar.") from exc
    try:
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-parse-as-library", "-O",
                        "-framework", "AppKit", "-framework", "Speech",
                        "-framework", "AVFoundation", "-framework", "ApplicationServices", "-framework", "UserNotifications", *map(str, NATIVE_SOURCES), "-o", str(executable)],
                       check=True, capture_output=True, text=True)
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)],
                       check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("Native app build failed: " + (exc.stderr or str(exc))[-5000:]) from exc


def create_app(home: Path, workspace: Path, python: Path, port: int, *, compiler=None) -> Path:
    """Compile a genuine native bundle; preserve settings and the login-item path."""
    if not 1 <= port <= 65535:
        raise ValueError("Choose a port between 1 and 65535.")
    if not workspace.is_dir() or not python.is_file():
        raise ValueError("The existing NeuroOS workspace or Python is missing.")
    source_id = hashlib.sha256(b"\0".join(path.read_bytes() for path in NATIVE_SOURCES)).hexdigest()
    original_workspace = workspace
    workspace = workspace.resolve()
    applications = home / "Applications"
    applications.mkdir(parents=True, exist_ok=True)
    destination = applications / APP_NAME
    config = {"workspace": str(workspace), "python": str(python),
              "workspaceID": hashlib.sha256(os.fsencode(workspace)).hexdigest(), "port": port}
    _, launch_script = scripts(workspace, python, port)
    if destination.exists() or destination.is_symlink():
        if destination.is_symlink():
            raise ValueError("Refusing to replace a symbolic link at the menu bar app path.")
        try:
            info = plistlib.loads((destination / "Contents/Info.plist").read_bytes())
            old_config = destination / "Contents/Resources/installation.json"
            matching = info.get("CFBundleIdentifier") == BUNDLE_ID and (
                (old_config.is_file() and json.loads(old_config.read_text()) == config) or
                (not old_config.exists() and
                 ((destination / "Contents/MacOS/NeuroOSMenuBar").read_text(),
                  (destination / "Contents/Resources/launch.command").read_text())
                 in {scripts(original_workspace, python, port), scripts(workspace, python, port)}))
        except (OSError, ValueError, UnicodeError, plistlib.InvalidFileException):
            matching = False
        if not matching:
            raise ValueError(f"{destination} belongs to another setup. Move it to Trash yourself and retry.")
        if (old_config.is_file() and info.get("CFBundleShortVersionString") == __version__
                and info.get("NeuroOSNativeSource") == source_id
                and (destination / "Contents/MacOS/NeuroOSMenuBar").is_file()):
            return destination
    compiler = compiler or compile_native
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
                "NeuroOSNativeSource": source_id,
                "LSUIElement": True,
                "LSMinimumSystemVersion": "12.0",
                "NSHighResolutionCapable": True,
                "NSMicrophoneUsageDescription": "Listen when you use voice input or explicitly enable on-device Hey Floki detection.",
                "NSSpeechRecognitionUsageDescription": "Recognize the wake phrase locally when enabled and transcribe requested voice commands. Manual dictation may use Apple online recognition.",
                "NSAppleEventsUsageDescription": "Run supported tasks in apps such as Music when you request them.",
            }, stream)
        (resources / "installation.json").write_text(json.dumps(config), encoding="utf-8")
        # Retain the explicit old terminal launcher only for support.
        launcher = resources / "launch.command"
        launcher.write_text(launch_script, encoding="utf-8")
        launcher.chmod(0o700)
        compiler(bundle)
        if not os.access(macos / "NeuroOSMenuBar", os.X_OK):
            raise RuntimeError("The native compiler produced no executable. The existing app was preserved.")
        backup = Path(temp) / "previous.app"
        if destination.exists():
            destination.rename(backup)
        try:
            bundle.rename(destination)
        except OSError:
            if backup.exists():
                backup.rename(destination)
            raise
    return destination


def run_from_terminal(port: int) -> None:
    """Check AX and serve in the same process. Reuse the installed native panel."""
    if sys.platform != "darwin":
        raise ValueError("The Terminal-hosted panel requires macOS.")
    from .diagnostics import check_access
    from .onboarding import settings, launch
    if dashboard_running(port):
        raise RuntimeError(f"NeuroOS is already running on port {port}. Quit NeuroOS Menu Bar and stop the old runtime with Ctrl+C in its Terminal, then retry.")
    config = settings()
    if not config or not config.get("native_agent"):
        raise ValueError("Run ./venv/bin/python -m neuroos setup and enable in-app control first.")
    if check_access(request=True):
        raise PermissionError("This Python process could not confirm access. Resolve the check above, then rerun the same command in Apple Terminal.")
    bundle = create_app(Path.home(), Path.cwd(), Path(sys.executable), port)
    def open_panel():
        # The socket is already bound, so notification polling cannot start
        # a competing child runtime before this one starts accepting requests.
        try:
            subprocess.run(["/usr/bin/open", str(bundle)], check=True)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError("Could not open the installed NeuroOS panel.") from exc
        print("Keep this Terminal open while using the waveform. Ctrl+C stops this runtime.", flush=True)
    launch(port, open_browser=False, on_ready=open_panel)


def install(port: int) -> None:
    if sys.platform != "darwin":
        raise ValueError("The menu bar companion is available on macOS only.")
    from .onboarding import settings, configure
    if not settings():
        configure()
    print("Building the native NeuroOS voice panel (first installation may take a moment)…", flush=True)
    bundle = create_app(Path.home(), Path.cwd(), Path(sys.executable), port)
    print(f"Installed: {bundle}")
    print("Click the waveform to speak without opening the browser. Right-click and choose Enable Hey Floki for hands-free commands.")
    try:
        subprocess.run(["/usr/bin/open", str(bundle)], check=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"Could not open {bundle}. Try opening it in Finder.") from exc


def run_menu(port: int, launcher: Path) -> None:
    """Compatibility with the old command-line menu bar launcher."""
    if not launcher.is_file():
        raise ValueError("Menu bar launcher missing; reinstall the companion.")
    install(port)
