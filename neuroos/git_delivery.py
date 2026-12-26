"""Create an independent Git branch without touching the operator checkout."""
from __future__ import annotations

import io
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .repository import MAX_PATCH_BYTES, MAX_REPO_BYTES, digest


def _run(directory, *args, data=None):
    env = {"PATH":os.environ.get("PATH",os.defpath), "HOME":str(directory),
           "GIT_CONFIG_GLOBAL":os.devnull, "GIT_CONFIG_NOSYSTEM":"1", "GIT_TERMINAL_PROMPT":"0"}
    try:
        return subprocess.run(["git","-C",str(directory),"-c","core.hooksPath=/dev/null",
                               "-c","gc.auto=0",*args], env=env, input=data, timeout=15,
                              check=True, capture_output=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Git bundle creation or verification failed") from exc


def _commit(repo, area, ref, message, timestamp):
    """Length-delimited blobs avoid checkout, filters and repository scripts."""
    stream = io.BytesIO()
    stream.write(f"commit {ref}\ncommitter Floki <floki@localhost> {timestamp} +0000\n".encode())
    msg = message.encode("utf-8")
    stream.write(f"data {len(msg)}\n".encode()+msg+b"\n")
    if area=="working" and repo.meta["files"]:
        stream.write(b"from refs/heads/baseline\n")
    stream.write(b"deleteall\n")
    names = repo.names() if area=="working" else sorted(repo.meta["files"])
    size = 0
    for name in names:
        data = repo._read(name,area)
        size += len(data)
        if size>MAX_REPO_BYTES:
            raise ValueError("Source exceeds bundle limit")
        if area=="base" and digest(data)!=repo.meta["files"][name]["sha256"]:
            raise ValueError("Original snapshot has changed")
        mode = "100755" if repo._path(name,area).stat().st_mode & 0o100 else "100644"
        stream.write(f"M {mode} inline {name}\ndata {len(data)}\n".encode())
        stream.write(data)
        stream.write(b"\n")
    return stream.getvalue()+b"\n"


def export_branch(ws, args):
    repo, name, branch, message = ws.repository, args["name"], args["branch"], args["message"]
    if not name.lower().endswith(".bundle") or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,55}",branch):
        raise ValueError("Use a .bundle name and a simple branch label")
    if not 1<=len(message.strip())<=160 or not message.isprintable():
        raise ValueError("Use a short single-line commit message")
    if not repo.changes():
        raise ValueError("No source changes to commit")
    fingerprint = repo.fingerprint()
    ref = "refs/heads/floki/"+branch
    timestamp = int(time.time())
    payload = b""
    if repo.meta["files"]:
        payload = _commit(repo, "base", "refs/heads/baseline", "Snapshot "+repo.meta["commit"], timestamp)
    payload += _commit(repo,"working",ref,message,timestamp)+b"done\n"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        build, check = root/"build", root/"check"
        for directory in (build,check):
            directory.mkdir()
            _run(directory,"init","--bare","--quiet","--template=")
        _run(build,"fast-import","--quiet","--done",data=payload)
        commit = _run(build,"rev-parse","--verify",ref).decode().strip()
        bundle = root/"export.bundle"
        _run(build,"bundle","create",str(bundle),ref)
        if bundle.stat().st_size>MAX_PATCH_BYTES:
            raise ValueError("Git bundle exceeds 2 MB, export a patch instead")
        _run(check,"bundle","verify",str(bundle))
        head = _run(check,"bundle","unbundle",str(bundle)).decode().split()
        if head != [commit,ref] or _run(check,"log","-1","--format=%s",commit).decode().strip()!=message.strip():
            raise ValueError("Commit verification failed")
        _run(check,"fsck","--strict","--no-reflogs",commit)
        # Compare the entire imported tree, including executable modes and paths.
        listing = _run(check,"ls-tree","-rz",commit)
        if listing!=_run(build,"ls-tree","-rz",ref) or repo.fingerprint()!=fingerprint:
            raise ValueError("Export tree changed")
        artifact = ws.create(name,bundle.read_bytes())
    return {"artifact":artifact,"branch":"floki/"+branch,"commit":commit,
            "workspace_fingerprint":fingerprint,"history":"independent snapshot"}
