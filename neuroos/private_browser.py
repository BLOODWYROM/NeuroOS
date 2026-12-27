"""Local, user-operated Chromium profiles. No model input or access to browser state."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import queue
import shutil
import stat
import threading
import time
from urllib.parse import urlsplit

from .research import public_url


def site_origin(value):
    url = public_url(value)
    parts = urlsplit(url)
    if parts.path!="/" or parts.query or "#" in value:
        raise ValueError("Supply just the HTTPS origin of the site")
    return "https://"+parts.netloc


def _directory(path):
    path.mkdir(mode=0o700,exist_ok=True)
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
        raise ValueError("Browser profiles require private, owner-only directories")


# Read only an explicit visible document selection. Never read form values,
# browser storage, headers, the address bar, a screenshot or a whole DOM.
SELECTION = """origin => {
  if (location.origin !== origin) return null;
  const s=window.getSelection();
  if (!s || s.isCollapsed || s.rangeCount!==1) return null;
  const range=s.getRangeAt(0);
  const excluded='form,input,textarea,select,[contenteditable],[role=textbox]';
  const node=range.commonAncestorContainer;
  const element=node.nodeType===1 ? node : node.parentElement;
  if (!element || element.closest(excluded) ||
      [...element.querySelectorAll(excluded)].some(e=>range.intersectsNode(e))) return null;
  return s.toString().slice(0,6001);
}"""


class Profile:
    def __init__(self,root,origin):
        self.root = Path(root)/"private-sites"
        self.origin = origin
        self.directory = self.root/hashlib.sha256(origin.encode()).hexdigest()
        self.context = self.engine = self.page = None
        self.busy = None

    def lock(self):
        import fcntl
        _directory(self.root)
        lock = os.open(self.directory.with_suffix(".lock"),os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            os.close(lock)
            raise ValueError("This profile is already in use") from None
        self.busy = lock

    def release(self):
        if self.busy is not None:
            os.close(self.busy)
            self.busy = None

    def forget(self):
        if self.context:
            raise ValueError("Close the profile first")
        self.lock()
        try:
            if self.directory.exists() or self.directory.is_symlink():
                _directory(self.directory)
                if (self.directory/"SingletonLock").is_symlink():
                    raise ValueError("Reopen and close Chromium cleanly before removing this profile")
                shutil.rmtree(self.directory)
        finally:
            self.release()

    def allowed(self,url):
        try:
            parsed=urlsplit(url)
            return (parsed.scheme+"://"+parsed.netloc)==self.origin and parsed.username is None
        except ValueError:
            return False

    def open(self):
        if self.context:
            self.page.bring_to_front()
            return
        from playwright.sync_api import sync_playwright
        self.lock()
        try:
            _directory(self.directory)
            self.engine=sync_playwright().start()
            self.context=self.engine.chromium.launch_persistent_context(
                self.directory, headless=False, chromium_sandbox=True,
                accept_downloads=False, service_workers="block",permissions=[],
                ignore_default_args=["--password-store=basic","--use-mock-keychain"],
                timeout=20000)
            self.context.route("**/*",lambda route:route.continue_() if self.allowed(route.request.url)
                               else route.abort())
            self.context.route_web_socket("**/*",lambda ws:ws.close())
            self.page=self.context.pages[0] if self.context.pages else self.context.new_page()
            for extra in self.context.pages[1:]:
                extra.close()
            self.context.on("page",lambda tab:tab.close())
            self.page.on("dialog",lambda dialog:dialog.dismiss())
            self.page.set_default_timeout(8000)
            self.page.goto(self.origin+"/",wait_until="domcontentloaded",timeout=18000)
            self.page.bring_to_front()
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            try:
                if self.context:
                    self.context.close()
            finally:
                if self.engine:
                    self.engine.stop()
        finally:
            self.context=self.page=self.engine=None
            self.release()

    def tick(self):
        if self.page:
            if self.page.is_closed():
                self.close()
            else:
                # The sync Playwright dispatcher needs to run between UI requests.
                self.page.wait_for_timeout(40)

    def selection(self):
        if not self.page or not self.allowed(self.page.url):
            raise ValueError("Select ordinary page text on the configured site first")
        value=self.page.evaluate(SELECTION,self.origin)
        if not isinstance(value,str) or not value.strip() or len(value)>6000 or len(value.encode())>24000:
            raise ValueError("Select 1–6000 characters outside forms and editable fields")
        return value.strip()


class PrivateBrowser:
    """Keep Playwright on one thread and serialize manual dashboard commands."""
    def __init__(self,root,site):
        self.profile=Profile(root,site_origin(site))
        self.jobs=queue.Queue(maxsize=2)
        self.thread=threading.Thread(target=self._run,daemon=True)
        self.thread.start()

    def _run(self):
        profile=self.profile
        started=0
        while True:
            try:
                command,reply=self.jobs.get(timeout=.04 if profile.page else 1)
            except queue.Empty:
                try:
                    if profile.page and time.monotonic()-started>1800:
                        profile.close()
                    else:
                        profile.tick()
                except Exception:
                    try:
                        profile.close()
                    except Exception:
                        pass
                continue
            try:
                if command=="shutdown":
                    profile.close()
                    return
                result={}
                if command=="open":
                    if not profile.context:
                        started=time.monotonic()
                    profile.open()
                elif command=="close":
                    profile.close()
                elif command=="forget":
                    profile.forget()
                elif command=="review":
                    result["text"]=profile.selection()
                elif command!="status":
                    raise ValueError("Unsupported private browser command")
                reply.put({**result,"open":bool(profile.page),"saved":profile.directory.is_dir(),
                           "origin":profile.origin})
            except Exception as exc:
                # Playwright exceptions can include URLs and page data.
                reply.put({"error":str(exc) if type(exc) is ValueError and command=="review"
                          else "Private browser operation failed. Check the window, profile permissions and Chromium installation."})

    def request(self,data):
        if not isinstance(data,dict) or (data!={"action":"forget","confirm":True} and
                (set(data)!={"action"} or data["action"] not in ("open","close","review","status"))):
            raise ValueError("Choose a private browser action")
        answer=queue.Queue(maxsize=1)
        try:
            self.jobs.put_nowait((data["action"],answer))
            result=answer.get(timeout=45)
        except (queue.Full,queue.Empty):
            raise ValueError("Browser busy. Check its status before retrying.") from None
        if "error" in result:
            raise ValueError(result["error"])
        return result

    def shutdown(self):
        self.jobs.put(("shutdown",None),timeout=45)
        self.thread.join(timeout=45)
