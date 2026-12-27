#!/bin/bash
# Build a Linux/Python 3.12 release bundle from the exact clean checkout.
# No provider credentials, deployment state or user workspace is packaged.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || { echo "Build on Linux x86_64" >&2; exit 1; }
python -c 'import sys; assert sys.version_info[:2] == (3,12), "Python 3.12 required"'
[[ $# == 1 && ! -e "$1" && ! -L "$1" ]] || { echo "Usage: $0 NEW_OUTPUT_DIRECTORY" >&2; exit 2; }
git diff --quiet HEAD -- || { echo "Commit tracked modifications before building." >&2; exit 1; }
rev=$(git rev-parse HEAD)
mkdir -m 700 -- "$1"
out=$(realpath "$1")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git archive "$rev" | tar -x -C "$tmp"
cd "$tmp"
mkdir "$out/wheelhouse" "$out/systemd"
python -m pip wheel --wheel-dir "$out/wheelhouse" '.[documents,browser]'
cp deployment/systemd/*.service deployment/systemd/*.example "$out/systemd/"
cp deployment/cloud/bootstrap.sh deployment/cloud/install-release.sh deployment/cloud/verify-release.py "$out/"
cp docs/deployment.md "$out/DEPLOYMENT.md"
printf '%s\n' "$rev" > "$out/REVISION"
cd "$out"
find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
python verify-release.py .
echo "Verified release bundle for $rev at $out"
