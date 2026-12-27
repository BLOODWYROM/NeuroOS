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
bash deployment/macos/build-wake.sh
.venv/bin/python -m neuroos.macos_login reload
open "$PWD/memory/Floki Wake.app"
echo 'Native Floki updated. Say “Floki” followed by your task.'
