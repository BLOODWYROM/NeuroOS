"""Linux launcher. Bind QEMU lifetime to the worker without preexec_fn in threads."""
import ctypes
import os
import signal
import sys


if __name__ == "__main__":
    libc = ctypes.CDLL(None, use_errno=True)
    # PR_SET_PDEATHSIG, then check the parent did not exit before registration.
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != int(sys.argv[1]):
        raise SystemExit(1)
    os.execv(sys.argv[2], sys.argv[2:])
