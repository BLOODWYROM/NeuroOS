#!/bin/sh
# Idempotent host preparation only. No package download, public listener,
# provider credentials, or automatic model/agent execution.
set -eu
umask 077
if ! id floki >/dev/null 2>&1; then
    useradd --system --create-home --home-dir /var/lib/floki --shell /usr/sbin/nologin floki
fi
install -d -m 0755 -o root -g root /opt/floki
install -d -m 0700 -o floki -g floki /srv/floki
# Share only this lock file with workers for offline backup exclusion.
if [ ! -e /srv/floki/.maintenance.lock ]; then
    install -m 0600 -o floki -g floki /dev/null /srv/floki/.maintenance.lock
fi
install -d -m 0750 -o root -g floki /etc/floki /etc/floki/tls /etc/floki/workers
