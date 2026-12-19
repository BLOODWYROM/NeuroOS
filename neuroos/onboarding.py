"""First-run, per-device setup. Permission prompts always require the owner."""
from __future__ import annotations
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from .planners import LocalModelPlanner

DEFAULT_MODEL="qwen2.5:3b"
CONFIG=Path("memory/installation.json")
DEFAULT={"model":DEFAULT_MODEL,"native_agent":False,"personal_whatsapp":False,"auto_plan":True,"screen_preview":False}
FIELDS=set(DEFAULT)


def settings(path=CONFIG):
    if not path.is_file():return None
    value=json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value,dict) or set(value)!=FIELDS or value["model"]!=DEFAULT_MODEL or any(type(value[k]) is not bool for k in FIELDS-{"model"}):
        raise ValueError("Invalid NeuroOS setup settings; run neuroos setup again")
    return value


def save_settings(value,path=CONFIG):
    if set(value)!=FIELDS or value["model"]!=DEFAULT_MODEL or any(type(value[k]) is not bool for k in FIELDS-{"model"}):
        raise ValueError("Invalid setup configuration")
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix=".setup-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as out:json.dump(value,out,indent=2)
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


def choose(question,default=False):
    suffix=" [Y/n] " if default else " [y/N] "
    answer=input(question+suffix).strip().casefold()
    return default if not answer else answer in {"yes","y"}


def ollama_ready():
    conn=http.client.HTTPConnection("127.0.0.1",11434,timeout=2)
    try:
        conn.request("GET","/api/tags")
        r=conn.getresponse()
        return r.status==200 and isinstance(json.loads(r.read(2_097_152)).get("models"),list)
    except (OSError,ValueError,AttributeError,http.client.HTTPException):
        return False
    finally:conn.close()


def ollama_executable():
    return shutil.which("ollama") or next((str(p) for p in (Path("/Applications/Ollama.app/Contents/Resources/ollama"),Path("/opt/homebrew/bin/ollama"),Path("/usr/local/bin/ollama")) if p.is_file() and os.access(p,os.X_OK)),None)


@contextmanager
def local_service():
    # Never terminate or change a preexisting service.
    process=None
    if not ollama_ready():
        executable=ollama_executable()
        if not executable:raise ValueError("Install Ollama from https://ollama.com/download, open it, then launch NeuroOS again.")
        env={**os.environ,"OLLAMA_HOST":"127.0.0.1:11434","OLLAMA_NO_CLOUD":"1"}
        process=subprocess.Popen([executable,"serve"],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(30):
                if ollama_ready():break
                if process.poll() is not None:raise RuntimeError("Ollama could not start. Open Ollama manually and relaunch.")
                time.sleep(.5)
            else:raise RuntimeError("Ollama did not become ready. Open it manually and relaunch.")
        except BaseException:
            if process.poll() is None:process.terminate()
            raise
    try:yield
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)


def ensure_model(*, interactive=True):
    try:LocalModelPlanner(DEFAULT_MODEL).check_installed()
    except RuntimeError as exc:
        if "not installed locally" not in str(exc):raise
        if not interactive: raise RuntimeError("Download the configured model in Terminal: ollama pull qwen2.5:3b") from exc
        executable=ollama_executable()
        if not executable:raise ValueError("Open the Ollama app and install qwen2.5:3b using its CLI")
        if not choose("Download the local Qwen 2.5 3B model (roughly 2 GB)?",True):
            raise ValueError("Model download declined. Restart setup whenever ready.")
        try:subprocess.run([executable,"pull",DEFAULT_MODEL],check=True,env={**os.environ,"OLLAMA_NO_CLOUD":"1","OLLAMA_HOST":"127.0.0.1:11434"})
        except subprocess.CalledProcessError as error:raise RuntimeError("Model download failed. Check connectivity and retry setup.") from error
        LocalModelPlanner(DEFAULT_MODEL).check_installed()


def request_accessibility():
    if sys.platform!="darwin":return False
    try:
        from ApplicationServices import AXIsProcessTrustedWithOptions,kAXTrustedCheckOptionPrompt
        return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt:True}))
    except (ImportError,AttributeError,OSError):
        print("Open System Settings → Privacy & Security → Accessibility and grant the Terminal running NeuroOS access.")
        return False


def request_screen():
    if sys.platform!="darwin":return False
    try:
        import Quartz
        if Quartz.CGPreflightScreenCaptureAccess():return True
        return bool(Quartz.CGRequestScreenCaptureAccess())
    except (ImportError,AttributeError,OSError):
        print("Open System Settings → Privacy & Security → Screen & System Audio Recording if you want previews.")
        return False


def configure():
    print("\nWelcome to NeuroOS — local desktop assistant")
    print("Your model, preferences and linked accounts stay on this device. Public research sends its search query to a search provider; browser speech recognition may use its provider's service.")
    print("Only grant access you want. Re-run neuroos setup to change choices. Stop or quit the launcher to end missions.")
    config=dict(DEFAULT)
    with local_service():
        ensure_model()
        if sys.platform=="darwin":
            config["native_agent"]=choose("Enable in-app control (macOS Accessibility, including supported editable controls)?",True)
            if config["native_agent"] and not request_accessibility():
                print("Approve Accessibility in System Settings when prompted, then relaunch NeuroOS. Until granted, app-control actions stop; plain launch and research still work.")
            config["screen_preview"]=choose("Request optional screen recording for supported desktop previews?")
            if config["screen_preview"]:request_screen()
        else:
            print("Native in-app Accessibility control is currently macOS-only; portable workflows remain available.")
        if choose("Link your own WhatsApp account for personal single-message sends?"):
            from .personal_whatsapp import login
            try:
                login();config["personal_whatsapp"]=True
            except Exception as exc:
                print("WhatsApp linking did not complete; sending stays disabled. Re-run setup to retry:",str(exc)[:200])
        config["auto_plan"]=choose("Automatically run ordinary supported task plans (no repeated per-action review)?",True)
    save_settings(config)
    print("Setup saved. Microphone access is requested by your browser when you first click Speak command or enable wake mode.")
    return config


def launch(port=8767, *, open_browser=True, interactive=True, on_ready=None):
    config=settings()
    if not config:
        if not interactive: raise ValueError("Run python -m neuroos setup in Terminal first.")
        config=configure()
    with local_service():
        ensure_model(interactive=interactive)
        from .server import serve
        from .menubar import workspace_id
        # Optional permission is checked at actual dispatch by the native adapter.
        serve(port,"memory/neuroos.sqlite3",open_browser=open_browser,mode="desktop",model=config["model"],auto_plan=config["auto_plan"],
              native_agent=config["native_agent"] and sys.platform=="darwin",personal_whatsapp=config["personal_whatsapp"],allow_preview=config["screen_preview"],launcher_id=workspace_id(), **({"on_ready":on_ready} if on_ready else {}))
