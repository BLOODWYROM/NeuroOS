#!/bin/bash
# User-local NeuroOS beta installation from this checked-out source.
set -euo pipefail
if [[ "$(uname -s)" != Darwin ]]; then
  echo "This installer is for macOS. See docs/public-beta.md for portable setup."
  exit 1
fi
SOURCE="$(cd "$(dirname "$0")" && pwd)"
DATA="$HOME/Library/Application Support/NeuroOS"
LAUNCHER="$HOME/Applications/NeuroOS.command"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Install Python 3.10+ from https://www.python.org/downloads/macos/ and retry."
  exit 1
fi
python3 -c 'import sys; assert sys.version_info >= (3,10), "Python 3.10+ required"'
echo "NeuroOS will install into: $DATA"
echo "It uses a private virtual environment; no administrator or sudo access required."
read -r -p "Continue with installation? [y/N] " answer
[[ "$answer" =~ ^[Yy]([Ee][Ss])?$ ]] || exit 0
umask 077
mkdir -p "$DATA" "$HOME/Applications"
python3 -m venv "$DATA/venv"
"$DATA/venv/bin/python" -m pip install "$SOURCE[desktop,native,personal-whatsapp,documents]"
cat > "$LAUNCHER" <<'LAUNCH'
#!/bin/bash
set -euo pipefail
DATA="$HOME/Library/Application Support/NeuroOS"
cd "$DATA"
exec "$DATA/venv/bin/python" -m neuroos launch
LAUNCH
chmod 700 "$LAUNCHER"
echo "Launcher installed: $LAUNCHER"
echo "Opening first-run setup. If Ollama is missing, install it from https://ollama.com/download first."
cd "$DATA"
"$DATA/venv/bin/python" -m neuroos launch
