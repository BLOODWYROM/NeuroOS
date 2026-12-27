#!/bin/bash
# Repeatable local acceptance. No provider sign-ins, messaging or privileged
# Mac input tests are performed automatically.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ "$(uname -s)" == Darwin && "$EUID" != 0 ]] || { echo "Run as your Mac login user." >&2; exit 1; }
export PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Ollama.app/Contents/Resources:/Applications/Docker.app/Contents/Resources/bin:$PATH"
app="$PWD/memory/Floki Wake.app/Contents/MacOS/FlokiWake"
[[ -x "$app" ]] || { echo "Build Floki first." >&2; exit 1; }

echo "=== Native macOS application ==="
"$app" --self-test
"$app" --window-check
"$app" --mac-launch-check
"$app" --mac-ocr-check

if [[ "${1:-}" == --native-only ]]; then exit 0; fi
[[ $# == 0 ]] || { echo "Usage: $0 [--native-only]" >&2; exit 2; }

echo "=== Managed services ==="
.venv/bin/python -m neuroos.macos_login status
.venv/bin/python -m playwright install chromium

echo "=== Automated and real local integrations ==="
.venv/bin/python - <<'PY'
import os
import subprocess
import sys
from neuroos.macos_login import current, PLIST, login_tools
from neuroos.doctor import ollama_status
from neuroos.mac_control import VISION_MODELS

config = current(PLIST)
tools = login_tools(config)
if not tools:
    raise SystemExit("Docker browser and terminal unconfigured; rerun Mac setup")
model = config["ProgramArguments"][-1]
vision = next((m for m in VISION_MODELS if m in ollama_status()["installed_models"]), None)
if not vision:
    raise SystemExit("No supported local vision model. Run FLOKI_INSTALL_VISION=1 bash deployment/macos/update-voice.sh")
env = dict(os.environ)
env.update(
    NEUROOS_TEST_DOCKER_SOCKET=tools["socket"],
    NEUROOS_TEST_SANDBOX_IMAGE=tools["sandbox"],
    NEUROOS_TEST_BROWSER_IMAGE=tools["browser"],
    NEUROOS_TEST_BROWSER_SECCOMP=tools["policy"],
    NEUROOS_TEST_PUBLIC_WEB="1",
    NEUROOS_TEST_UI="1",
    NEUROOS_TEST_LIVE_OLLAMA_MODEL=model,
    NEUROOS_TEST_MAC_VISION_MODEL=vision,
)
subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "neuroos_tests", "-v"], env=env, check=True)
PY
echo "=== Native client to real worker ==="
"$app" --api-check
.venv/bin/python -m neuroos.macos_login status
echo "Local automated gates passed. Conditional integration tests report skips."
echo "Still verify permissions, wake-word recognition, and app control in person."
echo "Open Floki's menu bar > Mac permission status… for current permission states."
