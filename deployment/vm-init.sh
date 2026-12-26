#!/bin/sh
# PID 1 inside the diskless guest only.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mkdir -p /dev /sys /proc /run /tmp
mount -t devtmpfs devtmpfs /dev
exec </dev/null >/dev/console 2>&1
mount -t proc proc /proc
ln -s /proc/self/fd /dev/fd
ln -s /proc/self/fd/0 /dev/stdin
ln -s /proc/self/fd/1 /dev/stdout
ln -s /proc/self/fd/2 /dev/stderr
mount -t sysfs sysfs /sys
mkdir -p /dev/pts /dev/shm
mount -t devpts -o gid=5,mode=620,ptmxmode=0666 devpts /dev/pts
mount -t tmpfs -o size=32m,nosuid,nodev,mode=1777 tmpfs /dev/shm
mount -t tmpfs -o size=64m,nosuid,nodev,mode=1777 tmpfs /tmp
mount -t tmpfs -o size=64m,nosuid,nodev,mode=0700,uid=65532,gid=65532 tmpfs /workspace
modprobe virtio_pci
modprobe virtio_console
for i in $(seq 1 100); do
    [ -c /dev/vport0p1 ] && break
    sleep .05
done
test -c /dev/vport0p1
ulimit -n 256
ulimit -f 65536

export FLOKI_VM_BOOT="$(cat /proc/sys/kernel/random/boot_id)"
exec 3<>/dev/vport0p1
exec timeout -k 2s 900s prlimit --nproc=128:128 -- setpriv --reuid=65532 --regid=65532 --clear-groups \
    --no-new-privs --bounding-set=-all python3 -I -u /opt/floki/computer_worker.py <&3 >&3 3>&-
