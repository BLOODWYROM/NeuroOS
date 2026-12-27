"""Read-only, commit-pinned GitHub connector. No general credential forwarding."""
import base64
import hashlib
import json
import re
from .repository import source_path

class GitHubReader:
    def __init__(self,repo,commit,token=None,transport=None):
        if not isinstance(repo,str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",repo) or any(x in (".","..") for x in repo.split("/")):
            raise ValueError("Invalid GitHub repository scope")
        if not isinstance(commit,str) or not re.fullmatch(r"[a-f0-9]{40}",commit):
            raise ValueError("GitHub connector requires an exact commit SHA")
        if token and (not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_]+",token)):
            raise ValueError("Invalid GitHub token")
        self.repo,self.commit,self._token,self.transport=repo,commit,token,transport
    def for_job(self,transport):
        return GitHubReader(self.repo,self.commit,self._token,transport)
    def _get(self,suffix):
        headers={"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28"}
        if self._token:
            headers["Authorization"]="Bearer "+self._token
        response=self.transport.request(f"https://api.github.com/repos/{self.repo}/{suffix}",headers=headers,types={"application/json"},redirects=0)
        if response.status!=200:
            raise ValueError("GitHub endpoint rejected or redirected")
        return json.loads(response.body)
    def _tree(self):
        data=self._get(f"git/commits/{self.commit}")
        if data.get("sha")!=self.commit:
            raise ValueError("Commit mismatch")
        sha=data["tree"]["sha"]
        if not re.fullmatch(r"[a-f0-9]{40}",sha):
            raise ValueError("Invalid tree hash")
        return self._get(f"git/trees/{sha}?recursive=1")
    def tree(self):
        data=self._tree()
        paths=[]
        for x in data["tree"]:
            if x.get("type")=="blob" and x.get("mode") in ("100644","100755"):
                try:
                    paths.append(source_path(x["path"]))
                except ValueError:
                    pass
        return {"repository":self.repo,"commit":self.commit,"paths":paths[:500],
                "truncated":bool(data.get("truncated")) or len(paths)>500}
    def read(self,path,start,end):
        path=source_path(path)
        if type(start) is not int or type(end) is not int or not 1<=start<=end<=start+200:
            raise ValueError("Invalid line range")
        tree=self._tree()
        entry=next((x for x in tree["tree"] if x.get("path")==path and x.get("type")=="blob" and x.get("mode") in ("100644","100755")),None)
        if not entry or entry.get("size",999999)>100000 or not re.fullmatch(r"[a-f0-9]{40}",entry.get("sha","")):
            raise ValueError("File missing, excluded or too large")
        data=self._get("git/blobs/"+entry["sha"])
        if data.get("encoding")!="base64" or data.get("size")!=entry["size"] or data.get("sha")!=entry["sha"]:
            raise ValueError("Invalid blob")
        raw=base64.b64decode(data["content"].replace("\n",""),validate=True)
        if len(raw)!=data["size"] or hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()!=entry["sha"]:
            raise ValueError("GitHub file hash mismatch")
        lines=raw.decode("utf-8").splitlines()
        return {"repository":self.repo,"commit":self.commit,"path":path,"start_line":start,"total_lines":len(lines),
                "content":"\n".join(lines[start-1:end])[:12000],"sha256":hashlib.sha256(raw).hexdigest()}
