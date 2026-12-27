#!/bin/bash
# One local macOS installation. Never run the installer or Floki as root.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ "$(uname -s)" == Darwin && "$EUID" != 0 ]] || { echo "Run as your regular Mac login user." >&2; exit 1; }
export PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin:$PATH"
temp=$(mktemp -d)
server=""
cleanup() {
  if [[ -n "$server" ]]; then
    kill "$server" 2>/dev/null || true
    wait "$server" 2>/dev/null || true
    server=""
  fi
  rm -rf "$temp"
}
trap cleanup EXIT
trap 'echo "Installation stopped at line $LINENO. Check the error above before retrying." >&2' ERR

echo "1/5   Preparing Python, Docker Desktop and Ollama"
if ! command -v brew >/dev/null; then
  curl -fsSL --retry 3 https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh -o "$temp/homebrew.sh"
  /bin/bash "$temp/homebrew.sh"
fi
command -v python3.12 >/dev/null || brew install python@3.12
if [[ ! -d /Applications/Docker.app ]]; then
  brew install --cask docker-desktop
fi
if ! command -v ollama >/dev/null; then
  export PATH="/Applications/Ollama.app/Contents/Resources:$PATH"
  command -v ollama >/dev/null || brew install ollama
fi
echo "Complete Docker Desktop's first-run prompts if shown."
open -a Docker
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[documents,browser]'
python -m playwright install chromium
bash deployment/macos/build-wake.sh

echo "2/5   Checking the local model"
export OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1
model=qwen2.5:3b-instruct
ready() { curl --max-time 3 -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; }
if ! ready; then
  ollama serve >"$temp/ollama.log" 2>&1 &
  server=$!
  for i in {1..60}; do ready && break; sleep 1; done
  ready || { tail -15 "$temp/ollama.log" >&2; exit 1; }
fi
ollama show "$model" >/dev/null 2>&1 || ollama pull "$model"
if [[ "${FLOKI_INSTALL_VISION:-0}" == 1 ]]; then
  ollama show qwen2.5vl:3b >/dev/null 2>&1 || ollama pull qwen2.5vl:3b
fi

echo "3/5   Preparing isolated browser and terminal images"
unset DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH DOCKER_HOST
socket=""
for i in {1..150}; do
  for candidate in "$HOME/.docker/run/docker.sock" /var/run/docker.sock; do
    if [[ -S "$candidate" ]] && docker --host "unix://$candidate" info >/dev/null 2>&1; then
      socket="$candidate"
      break 2
    fi
  done
  sleep 2
done
[[ -n "$socket" ]] || { echo "Docker Desktop has not started. Complete its setup and try again." >&2; exit 1; }
export DOCKER_HOST="unix://$socket"
docker pull python:3.12-slim
sandbox=$(docker image inspect --format '{{index .RepoDigests 0}}' python:3.12-slim)
# Send only the Dockerfile. No host workspace, credentials or memory in the build context.
docker build --load --provenance=false -t floki-local-browser:1.66.0 - < deployment/Dockerfile.browser-test
browser=$(docker image inspect --format '{{.Id}}' floki-local-browser:1.66.0)
curl -fsSL --retry 5 https://raw.githubusercontent.com/microsoft/playwright/v1.66.0/utils/docker/seccomp_profile.json -o "$temp/base.json"
[[ "$(git hash-object --no-filters "$temp/base.json")" == fddc05fb520affb145404e6f6f647ca96af8087d ]] || {
  echo "Unexpected Playwright security policy. Refusing to start." >&2
  exit 1
}
python deployment/browser-seccomp.py "$temp/base.json" "$temp/policy.json"
policy="$PWD/memory/browser-seccomp-$(shasum -a 256 "$temp/policy.json" | cut -d' ' -f1).json"
install -m 600 "$temp/policy.json" "$policy"

echo "4/5   Testing isolated Python execution and real Chromium interaction"
NEUROOS_TEST_DOCKER_SOCKET="$socket" NEUROOS_TEST_SANDBOX_IMAGE="$sandbox" \
NEUROOS_TEST_BROWSER_IMAGE="$browser" NEUROOS_TEST_BROWSER_SECCOMP="$policy" \
python -m unittest -v neuroos_tests.test_repository.SandboxTests.test_real_oci_execution \
  neuroos_tests.test_release_gates.ReleaseGates.test_browser_oci
cleanup
trap - EXIT

echo "5/5   Starting Floki at login with browser, terminal and local voice wake"
python -m neuroos.macos_login install --model "$model" --mac-tools "$sandbox" "$browser" "$socket" "$policy"
python -m neuroos.macos_login status
open "$PWD/memory/Floki Wake.app"
echo "Dashboard and Docker tools online. Check the Floki menu bar item for voice status."
echo "Allow microphone and speech recognition. Say Floki to open the native window."
