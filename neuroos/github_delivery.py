"""Operator-only, exact-review GitHub draft delivery from a verified local patch."""
from __future__ import annotations

import hashlib
import http.client
import json
import re

from .connectors import GitHubReader
from .oauth import ProviderTransport
from .repository import Repository, digest
from .work_tools import Workspace


class GitHubTransport(ProviderTransport):
    HOSTS = {"api.github.com"}


def _blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def _prepare(store, job_id, target, base, title):
    job = store.get(job_id)
    folder = store.repository_dir(job_id)
    if not folder or job["status"] != "delivered":
        raise ValueError("Publication requires a delivered repository job")
    if (not isinstance(base, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}",base)
            or ".." in base or base.endswith((".lock","."))):
        raise ValueError("Expected a simple target branch name")
    if not isinstance(title,str) or not 1 <= len(title) <= 128 or not title.isprintable() or title != title.strip():
        raise ValueError("Expected a short plain-text title")
    repo = Repository(folder)
    commit = repo.meta["commit"]
    GitHubReader(target, commit)  # Validate repository scope and SHA-1 commit.
    patch = repo.patch()
    fingerprint = repo.fingerprint()
    verified = {seq for e in job["events"] if e["kind"] == "verification" for seq in e["receipt_ids"]}
    receipt = next((e for e in reversed(job["events"]) if e["kind"] == "receipt"
                    and e["seq"] in verified and e.get("ok") and e["tool"] == "repo_export_patch"
                    and e["result"]["workspace_fingerprint"] == fingerprint),None)
    if not receipt or not patch:
        raise ValueError("Current changes require an exported patch cited in the verified delivery")
    artifact = receipt["result"]["artifact"]
    ws = Workspace(store.artifact_dir(job_id))
    if digest(patch) != artifact["sha256"] or ws.read(artifact["name"]) != patch:
        raise ValueError("Reviewed patch has changed")
    files = []
    changes = receipt["result"]["changes"]
    if not 1 <= len(changes) <= 50 or sum(c["bytes"] for c in changes) > 500000:
        raise ValueError("Publish at most 50 files totaling 500 KB")
    for change in changes:
        path = change["source"]
        if path.casefold().startswith(".github/") or path.casefold() in (".gitmodules", ".gitattributes"):
            raise ValueError("Publishing GitHub automation or Git control files is disabled")
        raw = repo._read(path)
        if b"\0" in raw or digest(raw) != change["sha256"]:
            raise ValueError("Only unchanged reviewed text files can be published")
        original = repo.meta["files"].get(path)
        mode = original["mode"] if original else "100644"
        before = _blob(repo._read(path, "base")) if original else None
        files.append(dict(path=path,mode=mode,type="blob",content=raw.decode("utf-8"),before=before))
    review = dict(repository=target, job=job_id, base=base, base_commit=commit,
                  branch="floki/"+job_id, title=title, draft=True, patch_sha256=digest(patch),
                  files=[{k:v for k,v in f.items() if k!="content"} |
                         {"sha256":digest(f["content"].encode())} for f in files])
    review["approval"] = digest(json.dumps(review,sort_keys=True).encode())
    return review, files, patch.decode("utf-8")


def preview(store, job_id, target, base, title):
    review, _, patch = _prepare(store,job_id,target,base,title)
    return {**review, "patch":patch}


def _tree(entry):
    if entry.get("truncated") is not False or not isinstance(entry.get("tree"),list):
        raise ValueError("Incomplete GitHub tree")
    return {v["path"]:(v["mode"],v["sha"]) for v in entry["tree"] if v["type"] != "tree"}


def _sha(value):
    if not isinstance(value,str) or not re.fullmatch("[0-9a-f]{40}",value):
        raise ValueError("Invalid GitHub object identifier")
    return value


def publish(store, job_id, target, base, title, approval, token, *, transport=None):
    with store.repository_guard(job_id):
        return _publish(store, job_id, target, base, title, approval, token, transport)


def _publish(store, job_id, target, base, title, approval, token, transport):
    review, files, _ = _prepare(store,job_id,target,base,title)
    if approval != review["approval"]:
        raise ValueError("Review does not match this exact publication")
    if not token or not re.fullmatch("[A-Za-z0-9_]{1,1024}",token):
        raise ValueError("Publication requires a dedicated GitHub token")
    client = transport or GitHubTransport()
    def api(path, data=None):
        headers={"Accept":"application/vnd.github+json","Authorization":"Bearer "+token,
                 "X-GitHub-Api-Version":"2026-03-10","User-Agent":"Floki","Content-Type":"application/json"}
        body=json.dumps(data,ensure_ascii=False).encode() if data is not None else None
        return client.request("POST" if body else "GET", f"https://api.github.com/repos/{target}/{path}", headers, body)
    def check_ref(name, sha):
        ref = api("git/ref/heads/"+name)
        if ref["ref"] != "refs/heads/"+name or ref["object"]["sha"] != sha:
            raise ValueError("Branch changed since review")
    parent = review["base_commit"]
    branch = review["branch"]
    try:
        check_ref(base,parent)
        original = api("git/commits/"+parent)
        if original["sha"] != parent:
            raise ValueError("GitHub base differs from snapshot")
        base_tree = _sha(original["tree"]["sha"])
        expected = _tree(api("git/trees/"+base_tree+"?recursive=1"))
        for item in files:
            path = item["path"]
            old = item.pop("before")
            if expected.get(path) != ((item["mode"],old) if old else None):
                raise ValueError("GitHub file differs from reviewed base")
            expected[path] = (item["mode"],_blob(item["content"].encode()))
    except (KeyError, TypeError, AttributeError, OSError, http.client.HTTPException) as exc:
        raise RuntimeError("Could not verify the GitHub base") from exc

    # Single admission, including after a timeout. Never replay an uncertain POST.
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        store.require_execution(db)
        if db.execute("SELECT status FROM jobs WHERE id=? AND status='delivered'", (job_id,)).fetchone() is None:
            raise ValueError("Objective no longer available")
        if db.execute("SELECT 1 FROM work_events WHERE job_id=? AND kind='github_dispatch'",(job_id,)).fetchone():
            raise ValueError("Publication previously attempted. Inspect GitHub before any further action.")
        store._event(db,job_id,"github_dispatch",{"message":"Approved draft publication started",
                     "approval":approval,"repository":target,"branch":branch})
    try:
        tree = _sha(api("git/trees", {"base_tree":base_tree,"tree":files})["sha"])
        if _tree(api("git/trees/"+tree+"?recursive=1")) != expected:
            raise ValueError("Published tree differs from review")
        sha = _sha(api("git/commits",{"message":title,"tree":tree,"parents":[parent]})["sha"])
        check = api("git/commits/"+sha)
        if (check["sha"] != sha or check["tree"]["sha"] != tree or check["message"] != title
                or [p["sha"] for p in check["parents"]] != [parent]):
            raise ValueError("Commit verification failed")
        check_ref(base,parent)
        api("git/refs",{"ref":"refs/heads/"+branch,"sha":sha})
        check_ref(branch,sha)
        number = api("pulls",{"head":branch,"base":base,"draft":True,"title":title})["number"]
        if type(number) is not int or number <= 0:
            raise ValueError("Invalid draft ID")
        pr = api("pulls/"+str(number))
        if (pr["number"] != number or pr["draft"] is not True or pr["state"] != "open"
                or pr["title"] != title or pr["head"]["sha"] != sha or pr["base"]["sha"] != parent
                or pr["head"]["ref"] != branch or pr["base"]["ref"] != base
                or any(pr[side]["repo"]["full_name"].casefold()!=target.casefold() for side in ("head","base"))):
            raise ValueError("Draft verification failed")
    except (KeyError, TypeError, AttributeError, ValueError, RuntimeError, OSError, http.client.HTTPException) as exc:
        store.event(job_id,"github_unconfirmed",{"message":"GitHub outcome unconfirmed. Inspect "+target+" branch "+branch})
        raise RuntimeError("Publication unconfirmed. Check GitHub branch "+branch+" before retrying.") from exc
    result = {"url":f"https://github.com/{target}/pull/{number}","commit":sha,"draft":True}
    store.event(job_id,"github_verified",{"message":"Draft pull request verified at "+result["url"],**result})
    return result
