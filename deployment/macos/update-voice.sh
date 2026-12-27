#!/bin/bash
# Update the native window and managed services, preserving configured model/images.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ "$(uname -s)" == Darwin && "$EUID" != 0 ]] || { echo "Run as your regular Mac login user."; exit 1; }
export PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin:$PATH"
if [[ ! -x .venv/bin/python || ! -e "$HOME/Library/LaunchAgents/com.neuroos.floki.local.plist" ]]; then
  exec bash deployment/macos/setup.sh
fi
.venv/bin/python -m pip install -e '.[documents,browser]'
.venv/bin/python -c 'from neuroos.macos_login import current,PLIST,require_idle; current(PLIST); require_idle()'
if ! .venv/bin/python -c 'from neuroos.macos_login import login_tools,current,PLIST; assert login_tools(current(PLIST))'; then
  exec bash deployment/macos/setup.sh
fi
socket=$(.venv/bin/python -c 'from neuroos.macos_login import login_tools,current,PLIST; print(login_tools(current(PLIST))["socket"])')
if ! docker --host "unix://$socket" info >/dev/null 2>&1; then
  open -gj -a Docker
  for i in {1..90}; do
    docker --host "unix://$socket" info >/dev/null 2>&1 && break
    sleep 2
  done
  docker --host "unix://$socket" info >/dev/null
fi
bash deployment/macos/build-wake.sh
.venv/bin/python -m neuroos.macos_login reload
if [[ "${FLOKI_INSTALL_VISION:-0}" == 1 ]]; then
  export OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1
  for i in {1..60}; do
    curl --max-time 3 -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && break
    sleep 1
  done
  ollama show qwen2.5vl:3b >/dev/null 2>&1 || ollama pull qwen2.5vl:3b
fi
open "$PWD/memory/Floki Wake.app"
echo 'Native Floki updated. Say “Floki” followed by your task.'
