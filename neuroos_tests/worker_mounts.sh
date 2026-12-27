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
  done < <(grep -E '^(ProtectSystem|NoNewPrivileges|TemporaryFileSystem|BindPaths|BindReadOnlyPaths|ReadOnlyPaths|ReadWritePaths)=' "$unit")
  echo "Checking $unit with ${properties[*]}"
  sudo systemd-run --collect --wait --pipe --uid="$(id -u)" "${properties[@]}" \
    /usr/bin/python3 -I -B "$PWD/neuroos_tests/mount_probe.py" "$root"
  grep -qx verified "$root/tenants/one/work/receipt"
  test -f "$root/tenants/two/work/hidden"
  rm "$root/tenants/one/work/receipt"
done
