#!/bin/bash
# Install a verified release onto a fresh, operator-prepared Linux VM.
# No provider API, firewall change, public service, model pull or secret setup.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
bundle="$PWD"
[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 && "$EUID" == 0 ]] || {
    echo "Run on an authorized Linux x86_64 host as the operator (sudo)." >&2; exit 1;
}
python3 -c 'import sys; assert sys.version_info[:2] == (3,12), "Python 3.12 required"'
# This installer refuses a live or existing installation, never overwrites it.
for target in /opt/floki/venv /opt/floki/REVISION /etc/systemd/system/floki-{hosted,worker@,vm-worker@}.service; do
    [[ ! -e "$target" && ! -L "$target" ]] || { echo "Existing installation at $target; use the reviewed upgrade procedure." >&2; exit 1; }
done
# Do not install as root from a mutable user-controlled directory. The operator
# must copy the verified bundle into root-owned private storage first.
python3 - "$bundle" <<'PY'
import os, stat, sys
from pathlib import Path
root=Path(sys.argv[1])
for path in [root, *root.parents, *root.rglob("*")]:
    info=path.lstat()
    if info.st_uid != 0 or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) or path.is_symlink():
        raise SystemExit("Bundle and its ancestors must be root-owned and not group/world writable: " + str(path))
PY
python3 verify-release.py "$bundle"
sh bootstrap.sh
python3 -m venv /opt/floki/venv
/opt/floki/venv/bin/python -m pip install --no-index --find-links "$bundle/wheelhouse" 'neuroos-agent[documents,browser]==1.0.0'
/opt/floki/venv/bin/python -m pip check
install -m 0644 REVISION /opt/floki/REVISION
install -m 0644 systemd/*.service /etc/systemd/system/
systemctl daemon-reload
echo "Floki $(cat REVISION) installed; services NOT started."
echo "Configure private TLS, tenant accounts, the local model and reviewed Docker/VM runtimes as described in DEPLOYMENT.md."
