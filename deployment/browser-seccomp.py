"""Derive a deny-default Chromium profile from a reviewed Playwright baseline.

Chromium's zygote chroots inside its newly created user namespace. With all
container capabilities dropped Docker's default capability-conditional rule
does not allow this syscall. Permit only the syscall, not a host capability;
Linux still enforces CAP_SYS_CHROOT in the caller's namespace.
"""
import json
import sys
from pathlib import Path


def derive(profile):
    if not isinstance(profile, dict) or profile.get("defaultAction") != "SCMP_ACT_ERRNO" or not isinstance(profile.get("syscalls"), list):
        raise ValueError("Expected a reviewed deny-default Playwright seccomp profile")
    # Preserve every existing rule, including the user namespace rules. Do not
    # change capabilities, mount policy, privileges or the default action.
    return {**profile, "syscalls": [*profile["syscalls"], {"names": ["chroot"], "action": "SCMP_ACT_ALLOW", "args": []}]}


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: browser-seccomp.py reviewed-baseline.json output.json")
    source, target = map(Path, sys.argv[1:])
    profile = derive(json.loads(source.read_text()))
    with target.open("x") as output:
        json.dump(profile, output, indent=2)
        output.write("\n")
