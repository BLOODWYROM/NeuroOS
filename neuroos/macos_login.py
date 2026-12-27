"""Per-user login service for the local Floki checkout. No microphone access."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time

from .doctor import ollama_status
from .operations import worker_status

LABEL = "com.neuroos.floki.local"
ROOT = Path(__file__).resolve().parents[1]
PLIST = Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")
DEFAULT_MODEL = "qwen2.5:3b-instruct"
MODULE = "neuroos.macos_login"
TOOL_ENV = "FLOKI_LOGIN_TOOLS"
WAKE_APP = ROOT / "memory" / "Floki Wake.app"


def docker_options(tools, verify=False):
    """Allow only explicit pinned images and a deny-default browser policy."""
    from .sandbox import DockerConfig, DockerSandbox
    if not isinstance(tools, dict) or set(tools) != {"sandbox", "browser", "socket", "policy", "digest"}:
        raise ValueError("Invalid login tool settings")
    sandbox = DockerConfig(tools["sandbox"], tools["socket"])
    browser = DockerConfig(tools["browser"], tools["socket"], seccomp_profile=tools["policy"])
    if hashlib.sha256(Path(browser.seccomp_profile).read_bytes()).hexdigest() != tools["digest"]:
        raise ValueError("Browser policy changed. Run the Mac installer again.")
    if verify:
        DockerSandbox(sandbox).preflight()
        DockerSandbox(browser).preflight()
    return ["--docker-socket", sandbox.socket, "--sandbox-image", sandbox.image,
            "--live-browser-image", browser.image, "--browser-seccomp", browser.seccomp_profile]


def login_tools(config):
    raw = config.get("EnvironmentVariables", {}).get(TOOL_ENV)
    return json.loads(raw) if raw else None


def definition(root, python, ollama, model, tools=None):
    config = {
        "Label": LABEL,
        "ProgramArguments": [str(python), "-m", MODULE, "run", "--ollama", str(ollama),
                             "--model", model],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "PYTHONUNBUFFERED": "1",
        },
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 15,
        "ExitTimeOut": 30,
        "Umask": 0o077,
        "StandardErrorPath": str(root / "memory" / "login.log"),
    }
    if tools is not None:
        docker_options(tools)
        env = config["EnvironmentVariables"]
        env["PATH"] = "/Applications/Docker.app/Contents/Resources/bin:" + env["PATH"]
        env[TOOL_ENV] = json.dumps(tools, sort_keys=True)
    return config


def dashboard_state():
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=2)
    try:
        conn.request("GET", "/")
        response = conn.getresponse()
        if response.status == 200 and b"<title>Floki " in response.read(1024):
            return "online"
    except ConnectionRefusedError:
        return "offline"
    except (OSError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return "port 8765 busy"


def health(model, tools=None):
    local = ollama_status()
    worker = worker_status(ROOT / "memory/work", operator=True)
    state = worker["state"]
    if state == "online" and model not in worker["capabilities"].get("models", []):
        state = "different model"
    if tools and state == "online":
        caps = worker["capabilities"]
        if not (caps.get("browser") and caps.get("sandbox") and
                caps.get("sandbox_image") == tools["sandbox"] and
                caps.get("browser_image") == tools["browser"] and
                caps.get("browser_policy") == tools["digest"]):
            state = "different tools"
    return {
        "dashboard": dashboard_state(),
        "worker": state,
        "Ollama": ("offline" if not local["available"] else
                   "online" if model in local["installed_models"] else f"missing {model}"),
    }


def commands(python, ollama, model, tools=None):
    return {
        "dashboard": [python, "-m", "neuroos", "dashboard", "--no-browser"],
        "Ollama": [ollama, "serve"],
        "worker": [python, "-m", "neuroos", "worker", "--model", model,
                   "--research", "--concurrency", "2"] + (docker_options(tools) if tools else []),
    }


def needed(states):
    # A manually started instance can remain in use until its terminal closes.
    if states["dashboard"] == "offline":
        yield "dashboard"
    if states["Ollama"] == "offline":
        yield "Ollama"
    elif states["Ollama"] == "online" and states["worker"] == "offline":
        yield "worker"


def preload(model):
    """One bounded, prompt-free warmup of the local default model."""
    conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=60)
    try:
        body = json.dumps({"model": model, "messages": [], "stream": False, "keep_alive": "15m"})
        conn.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = json.loads(response.read(16384))
        return response.status == 200 and isinstance(data, dict) and data.get("done") is True
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def supervise(ollama, model):
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    children = {}
    tools = json.loads(os.environ[TOOL_ENV]) if TOOL_ENV in os.environ else None
    args = commands(sys.executable, ollama, model, tools)
    if tools:
        subprocess.run(["/usr/bin/open", "-gj", "-a", "Docker"], check=False)
        subprocess.run(["/usr/bin/open", "-g", str(WAKE_APP)], check=False)
    retry = {}
    warmed = False
    bootstrap_deadline = time.monotonic() + 15
    try:
        while not stop.is_set():
            for name, proc in list(children.items()):
                if proc.poll() is not None:
                    print(f"{name} exited ({proc.returncode})", file=sys.stderr)
                    del children[name]
                    retry[name] = time.monotonic() + 15
            for name in needed(health(model)):
                if stop.is_set() or name in children or time.monotonic() < retry.get(name, 0):
                    continue
                env = os.environ.copy()
                if name == "Ollama":
                    env.update(OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NO_CLOUD="1")
                try:
                    children[name] = subprocess.Popen(
                        args[name], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL if name == "Ollama" else None)
                    if name == "worker" and not warmed and model == DEFAULT_MODEL:
                        warmed = True
                        Thread(target=preload, args=(model,), daemon=True).start()
                except OSError as exc:
                    print(f"Cannot start {name}: {exc}", file=sys.stderr)
                    retry[name] = time.monotonic() + 60
            # Start the worker as soon as its local dependencies come online.
            stop.wait(.5 if time.monotonic() < bootstrap_deadline else 5)
    finally:
        # Never send signals to a separately managed model server or manual worker.
        for name in ("worker", "dashboard", "Ollama"):
            proc = children.get(name)
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def current(path):
    if path.is_symlink():
        raise ValueError(f"Refusing symlink at {path}")
    if not path.exists():
        return None
    data = plistlib.loads(path.read_bytes())
    args = data.get("ProgramArguments", [])
    if (data.get("Label") != LABEL or data.get("WorkingDirectory") != str(ROOT)
            or args[1:4] != ["-m", MODULE, "run"] or len(args) != 8):
        raise ValueError(f"Another installation owns {path}. Remove it from its checkout first.")
    return data


def save(path, config):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            plistlib.dump(config, temp)
            temp.close()
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def launchctl(*args, check=True):
    result = subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=40)
    if check and result.returncode:
        raise RuntimeError(f"launchctl {args[0]} failed. {result.stderr.strip()}")
    return result.returncode == 0


def configure(config, *, restart=False):
    previous = current(PLIST)
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{LABEL}"
    loaded = launchctl("print", service, check=False)
    if loaded and not previous:
        raise RuntimeError(f"An unmanaged service already uses {LABEL}")
    if loaded and previous == config and not restart:
        return
    if loaded:
        launchctl("bootout", service)
    if config is None:
        PLIST.unlink(missing_ok=True)
        return
    try:
        save(PLIST, config)
        launchctl("bootstrap", domain, str(PLIST))
    except (OSError, RuntimeError, subprocess.SubprocessError):
        if previous:
            save(PLIST, previous)
            if loaded:
                launchctl("bootstrap", domain, str(PLIST))
        else:
            PLIST.unlink(missing_ok=True)
        raise


def require_idle():
    """Do not intentionally interrupt an active objective when updating the managed service."""
    import sqlite3
    db = ROOT / "memory/work/work.sqlite3"
    if not db.exists():
        return
    from .work_store import TERMINAL
    conn = sqlite3.connect(db.as_uri()+"?mode=ro", uri=True, timeout=4)
    try:
        marks = ",".join("?" for _ in TERMINAL)
        if conn.execute(f"SELECT 1 FROM jobs WHERE status NOT IN ({marks}) LIMIT 1", tuple(TERMINAL)).fetchone():
            raise ValueError("Finish or cancel active tasks before refreshing Floki")
    finally:
        conn.close()


def report(model, timeout, tools=None):
    deadline = time.monotonic() + timeout
    while True:
        states = health(model, tools)
        ready = all(state == "online" for state in states.values())
        if ready or time.monotonic() >= deadline:
            print(", ".join(f"{k} {v}" for k, v in states.items()))
            return ready
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "status", "uninstall", "run", "reload"))
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--ollama", type=Path)
    parser.add_argument("--mac-tools", nargs=4, metavar=("SANDBOX", "BROWSER", "SOCKET", "POLICY"))
    args = parser.parse_args()
    if args.mac_tools and args.action != "install":
        parser.error("--mac-tools is only available during installation")
    if sys.platform != "darwin" or os.getuid() == 0:
        parser.error("Run as your regular macOS login user, without sudo.")
    if args.action == "run":
        if not args.ollama or not args.ollama.is_absolute():
            parser.error("Missing absolute Ollama path")
        supervise(str(args.ollama), args.model)
        return 0
    if args.action == "uninstall":
        configure(None)
        print("Floki login startup removed. Your workspace and shortcuts are unchanged.")
        return 0
    if args.action == "reload":
        config = current(PLIST)
        if not config:
            parser.error("No managed Floki login service. Run the full Mac installer.")
        tools = login_tools(config)
        if not tools:
            parser.error("The existing service has no Docker tools. Run the full Mac installer.")
        require_idle()
        docker_options(tools, verify=True)
        configure(config, restart=True)
        return 0 if report(config["ProgramArguments"][-1], 120, tools) else 1
    if args.action == "status":
        config = current(PLIST)
        if not config:
            print("Floki login startup is not installed.")
            return 1
        loaded = launchctl("print", f"gui/{os.getuid()}/{LABEL}", check=False)
        print("Login service loaded." if loaded else "Login service is not loaded.")
        return 0 if report(config["ProgramArguments"][-1], 0, login_tools(config)) and loaded else 1

    if sys.prefix == sys.base_prefix or not (ROOT / "pyproject.toml").is_file():
        parser.error("Use .venv/bin/python from the Floki checkout.")
    ollama = args.ollama or Path(shutil.which("ollama") or "/Applications/Ollama.app/Contents/Resources/ollama")
    if not ollama.is_absolute() or not ollama.is_file() or not os.access(ollama, os.X_OK):
        parser.error("Install Ollama or specify --ollama /absolute/path/to/ollama")
    from .planners import LocalModelPlanner
    LocalModelPlanner(args.model)
    states = health(args.model)
    if states["dashboard"].startswith("port") or states["worker"] == "different model":
        parser.error(f"Check your running services first. {states}")
    if states["Ollama"].startswith("missing"):
        parser.error(f"Ollama needs {args.model}. Choose an installed model with --model.")
    (ROOT / "memory").mkdir(mode=0o700, exist_ok=True)
    tools = None
    if args.mac_tools:
        sandbox, browser, socket, policy = args.mac_tools
        if not (WAKE_APP / "Contents/MacOS/FlokiWake").is_file():
            parser.error("Build the wake app before enabling Mac tools")
        tools = dict(sandbox=sandbox, browser=browser, socket=socket, policy=policy,
                     digest=hashlib.sha256(Path(policy).read_bytes()).hexdigest())
        docker_options(tools, verify=True)
    if tools is not None:
        require_idle()
    configure(definition(ROOT, sys.executable, ollama, args.model, tools), restart=tools is not None)
    print("Floki login startup installed. Checking services…", flush=True)
    if report(args.model, 120 if tools else 45, tools):
        print("Ready at http://127.0.0.1:8765")
        return 0
    print("Startup installed but not ready. Check memory/login.log and Ollama's installed models.")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
        sys.exit(f"Floki login: {exc}")
