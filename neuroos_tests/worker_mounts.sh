#!/usr/bin/env bash
# Disposable GitHub runner only. Never use a live data root or launch a worker.
set -euo pipefail
root="$(mktemp -d "$RUNNER_TEMP/floki-mounts.XXXXXXXX")"
trap 'rm -rf -- "$root"' EXIT
mkdir -p "$root/tenants"/{one,two}/work
touch "$root/.maintenance.lock" "$root/tenants/two/work/hidden" "$root/identity.sqlite3"
for unit in deployment/systemd/*worker@.service; do
  properties=()
  while read -r setting; do
    setting="${setting//\/srv\/floki/$root}"
    properties+=("--property=${setting//%i/one}")
  done < <(grep -E '^(ProtectSystem|NoNewPrivileges|TemporaryFileSystem|BindPaths|ReadWritePaths)=' "$unit")
  sudo systemd-run --quiet --collect --wait --pipe --uid="$(id -u)" "${properties[@]}" \
    /bin/bash -eu -c '
      test "$(id -u)" != 0
      test -r "$1/identity.sqlite3"
      test ! -w "$1/identity.sqlite3"
      test ! -e "$1/tenants/two"
      exec 9<>"$1/.maintenance.lock"
      flock -sn 9
      echo verified > "$1/tenants/one/work/receipt"
    ' probe "$root"
  grep -qx verified "$root/tenants/one/work/receipt"
  test -f "$root/tenants/two/work/hidden"
  rm "$root/tenants/one/work/receipt"
done
