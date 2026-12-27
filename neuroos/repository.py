"""Operator-authorized Git snapshot, isolated source edits and patch exports.

No model-controlled host paths, Git mutations, checkout hooks, or host shell.
Only committed regular blobs are imported; original repository remains untouched.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

MAX_REPO_BYTES = 16_000_000
MAX_REPO_FILES = 1200
MAX_SOURCE_BYTES = 500_000
MAX_PATCH_BYTES = 2_000_000


def source_path(value: str) -> str:
    if not isinstance(value, str) or len(value) > 240 or not re.fullmatch(r"[A-Za-z0-9_.@+/-]+", value):
        raise ValueError("Use a simple relative repository path")
    parts = value.split("/")
    if any(not p or p in (".", "..") or p.casefold() == ".git" for p in parts):
        raise ValueError("Repository path escapes allowed namespace")
    if any(p.casefold() == ".env" or p.casefold().startswith(".env.") or
           p.casefold().endswith((".pem", ".key", ".p12", ".pfx")) for p in parts):
        raise ValueError("Potential credential file excluded")
    return value


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git(repo: Path, *args: str, timeout: int = 10) -> bytes:
    # Local Git object reads only; do not run hooks, repo scripts or external diff.
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(repo),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1",
           "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        process = subprocess.run(["git", "--no-pager", "-C", str(repo), *args],
                                 env=env, capture_output=True, check=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Could not read the operator-selected Git repository") from exc
    return process.stdout


def snapshot(repo: Path, destination: Path) -> dict:
    """Copy a bounded committed tree without altering or executing the source."""
    repo = repo.resolve(strict=True)
    if not repo.is_dir():
        raise ValueError("Repository must be a directory")
    commit = _git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("Invalid Git commit")
    raw = _git(repo, "ls-tree", "-r", "-l", "-z", commit)
    entries, excluded = [], []
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, path_raw = record.split(b"\t", 1)
        mode, kind, sha, size = meta.decode().split()
        try:
            path = path_raw.decode("utf-8")
            source_path(path)
        except (UnicodeError, ValueError):
            excluded.append("Unsupported or credential-like path")
            continue
        if mode not in ("100644", "100755") or kind != "blob":
            excluded.append(path + " (non-regular entry)")
            continue
        entries.append((path, sha, int(size), mode))
    if len(entries) > MAX_REPO_FILES or sum(e[2] for e in entries) > MAX_REPO_BYTES:
        raise ValueError("Repository exceeds snapshot limits (1200 files / 16 MB)")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination.mkdir(mode=0o700)
    try:
        start = time.monotonic()
        manifest = {}
        for name, sha, size, mode in entries:
            if time.monotonic() - start > 60:
                raise RuntimeError("Repository snapshot time budget exceeded")
            data = _git(repo, "cat-file", "blob", sha, timeout=5)
            if len(data) != size:
                raise RuntimeError("Git blob size changed")
            for area in ("base", "working"):
                path = destination / area / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(0o700 if mode == "100755" else 0o600)
            manifest[name] = {"sha256": digest(data), "bytes": size, "mode": mode}
        for area in ("base", "working"):
            (destination / area).mkdir(exist_ok=True)
        meta = {"commit": commit, "files": manifest, "excluded_count": len(excluded),
                "excluded": excluded[:50]}
        (destination / "manifest.json").write_text(json.dumps(meta), encoding="utf-8")
        return {"commit": commit, "files": len(manifest), "excluded_count": len(excluded)}
    except BaseException:
        shutil.rmtree(destination)
        raise


def empty_project(destination: Path) -> dict:
    """Create an empty, explicitly authorized source workspace."""
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination.mkdir(mode=0o700)
    try:
        (destination / "base").mkdir()
        (destination / "working").mkdir()
        (destination / "manifest.json").write_text(json.dumps(
            {"commit": "new", "files": {}, "excluded_count": 0, "excluded": []}), encoding="utf-8")
        return {"commit": "new", "files": 0, "excluded_count": 0}
    except BaseException:
        shutil.rmtree(destination)
        raise


class Repository:
    def __init__(self, root: Path):
        self.root = root
        if not (root / "manifest.json").is_file() or root.resolve() != root:
            raise ValueError("This objective has no authorized repository")
        self.meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))

    def summary(self):
        return {"commit": self.meta["commit"], "files": len(self.names()),
                "excluded_count": self.meta["excluded_count"]}

    def _path(self, name, area="working"):
        source_path(name)
        base = self.root / area
        path = base / name
        if base.resolve() != base or path.resolve() != path:
            raise ValueError("Symlinks are not allowed in source workspace")
        return path

    def _read(self, name, area="working"):
        path = self._path(name, area)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REPO_BYTES:
                raise ValueError("Source must be a bounded regular file")
            data = f.read(MAX_REPO_BYTES + 1)
        if len(data) > MAX_REPO_BYTES:
            raise ValueError("Source file limit exceeded")
        return data

    def names(self):
        paths = []
        for directory, dirs, files in os.walk(self.root / "working", followlinks=False):
            if any((Path(directory) / d).is_symlink() for d in dirs):
                raise ValueError("Symlink in repository workspace")
            for file in files:
                name = (Path(directory) / file).relative_to(self.root / "working").as_posix()
                paths.append(source_path(name))
        if len(paths) > MAX_REPO_FILES:
            raise ValueError("Source file quota exceeded")
        return sorted(paths)

    def tree(self, prefix: str = ""):
        if prefix:
            source_path(prefix)
        paths = [p for p in self.names() if not prefix or p == prefix or p.startswith(prefix + "/")]
        return {"commit": self.meta["commit"], "paths": paths[:200], "total": len(paths),
                "truncated": len(paths) > 200, "excluded_count": self.meta["excluded_count"]}

    def read(self, name, start, end):
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= start + 300:
            raise ValueError("Read 1–301 lines at a time")
        data = self._read(name)
        if len(data) > MAX_SOURCE_BYTES:
            raise ValueError("Source too large to read as text")
        text = data.decode("utf-8")
        if "\0" in text:
            raise ValueError("Binary source is not editable")
        lines = text.splitlines(keepends=True)
        selected = "".join(lines[start-1:end])
        if len(selected) > 6000:
            raise ValueError("Requested text range exceeds 6,000 characters; use fewer lines")
        return {"source": name, "sha256": digest(data), "content": selected,
                "start_line": start, "end_line": min(end, len(lines)), "total_lines": len(lines)}

    def write(self, name, expected_sha, content):
        path = self._path(name)
        if not isinstance(content, str) or "\0" in content:
            raise ValueError("Source content must be text")
        data = content.encode("utf-8")
        if len(data) > MAX_SOURCE_BYTES:
            raise ValueError("Source edit exceeds size limit")
        exists = path.exists()
        if exists:
            old = self._read(name)
            if expected_sha != digest(old):
                raise ValueError("Source changed; read it again before editing")
            if "\0" in old.decode("utf-8"):
                raise ValueError("Binary source is not editable")
            old_mode = path.stat().st_mode & 0o777
        else:
            if expected_sha != "new":
                raise ValueError("Use expected_sha=new for a new source file")
            old_mode = 0o600
            if len(self.names()) >= MAX_REPO_FILES:
                raise ValueError("Source file quota exceeded")
        current_size = sum(self._path(p).stat().st_size for p in self.names())
        if current_size - (path.stat().st_size if exists else 0) + len(data) > MAX_REPO_BYTES:
            raise ValueError("Source workspace size quota exceeded")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name_tmp = tempfile.mkstemp(prefix=".neuro-edit-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(name_tmp, old_mode)
            os.replace(name_tmp, path)
        finally:
            Path(name_tmp).unlink(missing_ok=True)
        if self._read(name) != data:
            raise RuntimeError("Source read-back mismatch")
        return {"source": name, "sha256": digest(data), "bytes": len(data), "created": not exists}

    def edit(self, name, expected_sha, old_text, new_text):
        data = self._read(name)
        if digest(data) != expected_sha:
            raise ValueError("Source changed; read it again before editing")
        text = data.decode("utf-8")
        if not old_text or text.count(old_text) != 1:
            raise ValueError("Exact replacement text must occur once")
        return self.write(name, expected_sha, text.replace(old_text, new_text, 1))

    def changes(self):
        changes = []
        for name in self.names():
            current = self._read(name)
            original = self.meta["files"].get(name)
            if not original or digest(current) != original["sha256"]:
                changes.append({"source": name, "sha256": digest(current),
                                "kind": "modified" if original else "added", "bytes": len(current)})
        return changes

    def fingerprint(self):
        # Bound total bytes, include filenames and hashes (stable over repeated tests).
        items = []
        size = 0
        for name in self.names():
            data = self._read(name)
            size += len(data)
            if size > MAX_REPO_BYTES:
                raise ValueError("Source workspace exceeds size limit")
            items.append((name, digest(data)))
        return digest(json.dumps(items, ensure_ascii=True).encode())

    def patch(self):
        chunks = []
        for change in self.changes():
            name = change["source"]
            old = self._read(name, "base").decode("utf-8") if change["kind"] == "modified" else ""
            new = self._read(name).decode("utf-8")
            before = old.splitlines(keepends=True)
            after = new.splitlines(keepends=True)
            if old == new and change["kind"] != "added":
                continue
            chunks.append(f"diff --git a/{name} b/{name}\n")
            if change["kind"] == "added":
                chunks.append("new file mode 100644\n")
                if not new:
                    chunks.append("index 0000000..e69de29\n")
            for line in difflib.unified_diff(before, after, fromfile=f"a/{name}" if change["kind"] == "modified" else "/dev/null",
                                             tofile=f"b/{name}", lineterm="\n"):
                chunks.append(line)
                if not line.endswith("\n"):
                    chunks.append("\n\\ No newline at end of file\n")
        payload = "".join(chunks).encode("utf-8")
        if len(payload) > MAX_PATCH_BYTES:
            raise ValueError("Patch size limit exceeded")
        return payload

    def export_zip(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name in self.names():
                archive.writestr(name, self._read(name))
        payload = buffer.getvalue()
        if len(payload) > MAX_PATCH_BYTES:
            raise ValueError("ZIP exceeds downloadable artifact limit")
        with zipfile.ZipFile(io.BytesIO(payload)) as check:
            if check.testzip() is not None or sorted(check.namelist()) != self.names():
                raise RuntimeError("ZIP verification failed")
        return payload

    def archive(self):
        """A bounded tar input for an ephemeral sandbox, no host directory mount."""
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as tar:
            size = 0
            for name in self.names():
                data = self._read(name)
                size += len(data)
                if size > MAX_REPO_BYTES:
                    raise ValueError("Source archive exceeds workspace limit")
                item = tarfile.TarInfo(name)
                item.size = len(data)
                item.mode = 0o755 if self._path(name).stat().st_mode & 0o100 else 0o644
                tar.addfile(item, io.BytesIO(data))
        return stream.getvalue()


def continue_project(previous: Path, destination: Path) -> dict:
    """Fork the finished working tree, preserving the original patch baseline."""
    source = Repository(previous)
    if (previous / "manifest.json").is_symlink():
        raise ValueError("Unexpected linked manifest")
    fingerprint = source.fingerprint()
    if not set(source.meta["files"]).issubset(source.names()):
        raise ValueError("Missing original source file")
    destination.mkdir(mode=0o700)
    try:
        for area in ("working", "base"):
            (destination / area).mkdir(mode=0o700)
            size = 0
            names = source.names() if area == "working" else source.meta["files"]
            for name in names:
                data = source._read(name, area)
                size += len(data)
                if size > MAX_REPO_BYTES:
                    raise ValueError("Source exceeds snapshot limit")
                if area == "base" and digest(data) != source.meta["files"][name]["sha256"]:
                    raise ValueError("Repository baseline changed")
                target = destination / area / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as out:
                    out.write(data)
                target.chmod(0o700 if source._path(name, area).stat().st_mode & 0o100 else 0o600)
        (destination / "manifest.json").write_text(json.dumps(source.meta), encoding="utf-8")
        fork = Repository(destination)
        if fork.fingerprint() != fingerprint:
            raise ValueError("Source changed during copy")
        return {**fork.summary(), "workspace_fingerprint": fingerprint}
    except BaseException:
        shutil.rmtree(destination)
        raise
