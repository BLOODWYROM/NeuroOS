"""Local Windows/Linux app discovery and dispatch; no shell or remote agent."""
from __future__ import annotations
import configparser
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unicodedata

from .missions import (APPS, BROWSERS, MAX_LAUNCHES, AppLaunchRejected, MacTools,
                       app_name, website_url)


@dataclass(frozen=True)
class AppEntry:
    name: str
    identifier: str


def _key(value):
    return "".join(c for c in unicodedata.normalize("NFKC",value).casefold() if c.isalnum())


def windows_apps(run=subprocess.run):
    # A fixed, read-only command; no user or model text is interpolated.
    command = ["powershell.exe","-NoProfile","-NonInteractive","-Command",
               "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"]
    result=run(command,check=True,capture_output=True,text=True,timeout=12)
    if len(result.stdout)>2_000_000:
        raise RuntimeError("Installed app listing is too large")
    rows=json.loads(result.stdout or "[]")
    if isinstance(rows,dict):
        rows=[rows]
    entries=[]
    for row in rows if isinstance(rows,list) else []:
        if not isinstance(row,dict): continue
        name,identifier=row.get("Name"),row.get("AppID")
        if (isinstance(name,str) and isinstance(identifier,str) and name.strip() and identifier.strip()
                and len(name)<=180 and len(identifier)<=400 and all(c.isprintable() for c in identifier)
                and not any(c in identifier for c in ('"','\r','\n'))):
            entries.append(AppEntry(name,identifier))
    return entries


def linux_app_dirs():
    home=Path(os.environ.get("XDG_DATA_HOME",str(Path.home()/".local/share")))
    system=os.environ.get("XDG_DATA_DIRS","/usr/local/share:/usr/share").split(":")
    return [home/"applications", *(Path(p)/"applications" for p in system if p.startswith("/")),
            Path.home()/".local/share/flatpak/exports/share/applications",
            Path("/var/lib/flatpak/exports/share/applications"),Path("/var/lib/snapd/desktop/applications")]


def linux_apps(dirs=None):
    entries={}
    for directory in dirs if dirs is not None else linux_app_dirs():
        try:
            paths=directory.glob("**/*.desktop")
            for path in paths:
                if len(entries)>=1500: break
                # Respect XDG precedence, including user entries that hide a
                # system entry. Never interpret the Exec string ourselves.
                identity=str(path.relative_to(directory)).replace("/","-")
                if identity in entries: continue
                try:
                    if not path.is_file() or path.stat().st_size>128_000: continue
                    parser=configparser.ConfigParser(interpolation=None,strict=False)
                    parser.read(path,encoding="utf-8")
                    section=parser["Desktop Entry"]
                    if section.get("Hidden","false").lower()=="true":
                        entries[identity]=None;continue
                    if section.get("Type")!="Application" or section.get("NoDisplay","false").lower()=="true":
                        entries[identity]=None;continue
                    name=section.get("Name","").strip()
                    if name and len(name)<=180:
                        entries[identity]=AppEntry(name,str(path.absolute()))
                except (OSError,ValueError,KeyError,configparser.Error,UnicodeError):
                    continue
        except OSError:
            continue
    return [entry for entry in entries.values() if entry]


class PortableBackend:
    live=True
    mode="desktop"
    permission_status={"screen_recording":None,"accessibility":None}
    def __init__(self, platform=None):
        self.platform=platform or sys.platform
        if not (self.platform=="win32" or self.platform.startswith("linux")):
            raise RuntimeError("Desktop companion supports macOS, Windows and Linux")
        self.platform_label="Windows" if self.platform=="win32" else "Linux"

    def frontmost(self):
        raise RuntimeError("Foreground verification is unavailable on this platform")

    @property
    def pg(self):
        raise PermissionError("Synthetic input is not enabled on this platform")

    def observe(self):
        raise PermissionError("Screen previews are not enabled on this platform")


ALIASES={
    "finder":("File Explorer","Files","File Manager"),
    "textedit":("Notepad","Text Editor","Kate","Mousepad"),
    "calculator":("Calculator","GNOME Calculator","KCalc"),
    "chrome":("Google Chrome","Chromium"),
    "google chrome":("Google Chrome","Chromium"),
    "vs code":("Visual Studio Code","Code"),
    "vscode":("Visual Studio Code","Code"),
    "terminal":("Windows Terminal","Terminal","Konsole"),
    "settings":("Settings","System Settings"),
}
BROWSER_LABELS={
    "com.google.Chrome":("Google Chrome","Chromium"),
    "org.mozilla.firefox":("Firefox",),
    "com.microsoft.edgemac":("Microsoft Edge",),
    "com.apple.Safari":("Safari",),
}


class PortableTools(MacTools):
    def __init__(self,backend,draft_dir=None):
        super().__init__(backend,draft_dir)
        self._entries=None
        self._loaded=0.0

    def catalog(self):
        if self._entries is None or time.monotonic()-self._loaded>60:
            self._entries=windows_apps() if self.backend.platform=="win32" else linux_apps()
            self._loaded=time.monotonic()
        return self._entries

    def list_apps(self):
        return sorted(set(entry.name for entry in self.catalog()),key=str.casefold)

    def _find(self,name):
        aliases=(name,*ALIASES.get(name.casefold(),()))
        for alias in aliases:
            matches=[entry for entry in self.catalog() if _key(entry.name)==_key(alias)]
            unique={entry.identifier:entry for entry in matches}
            if len(unique)>1:
                raise AppLaunchRejected(f"More than one installed application matches {name}.")
            if unique:
                return next(iter(unique.values()))
        return None

    def installed_app(self,name):
        try:
            return self._find(app_name(name)) is not None
        except (OSError,subprocess.SubprocessError,ValueError,RuntimeError):
            return None

    def _launch(self,entry,cancelled,urls=()):
        self._check(cancelled)
        if self.backend.platform=="win32":
            if urls:
                raise ValueError("Selected browser URL launch is unavailable; use the default browser or open the app separately.")
            subprocess.Popen(["explorer.exe","shell:AppsFolder\\"+entry.identifier],
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        else:
            gio=shutil.which("gio")
            if not gio:
                raise RuntimeError("Linux launch requires the desktop's gio command")
            subprocess.run([gio,"launch",entry.identifier,*urls],check=True,timeout=12,capture_output=True)
        return {"name":entry.name,"bundle":"","dispatched":True}

    def open_named(self,name,cancelled):
        entry=self._find(app_name(name))
        if not entry:
            raise AppLaunchRejected(f"No installed app named {name}. Try 'list installed apps'.")
        return self._launch(entry,cancelled)

    def open_app(self,app,cancelled,path=None):
        if path is not None:
            self.open_artifact(path,cancelled)
            return {"name":"Default document viewer","bundle":"","dispatched":True}
        name=app if app in ALIASES else APPS[app][0]
        return self.open_named(name,cancelled)

    def open_websites(self,addresses,cancelled,browser=""):
        self._check(cancelled)
        if not 1<=len(addresses)<=MAX_LAUNCHES:
            raise ValueError("Invalid number of websites")
        safe=[website_url(a) for a in addresses]
        if any(u is None for u in safe):
            raise ValueError("Expected explicit HTTPS website addresses")
        if browser:
            labels=BROWSER_LABELS.get(browser,())
            if not labels: raise ValueError("Unknown browser")
            if self.backend.platform=="win32":
                # Use known installed executables only, never PowerShell or
                # strings furnished by a model. Registry App Paths normally
                # supplies the installed path; if unavailable, fail visibly.
                names={"com.google.Chrome":"chrome.exe","org.mozilla.firefox":"firefox.exe","com.microsoft.edgemac":"msedge.exe"}
                exe=names.get(browser)
                if not exe: raise ValueError("This browser is unavailable on Windows")
                executable=self._browser_executable(exe)
                if not executable: raise ValueError("Selected browser is not installed or discoverable")
                subprocess.Popen([executable,*safe],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                return
            entry=next((x for label in labels if (x:=self._find(label))),None)
            if not entry: raise ValueError("Selected browser is not installed or discoverable")
            self._launch(entry,cancelled,tuple(safe))
            return
        for url in safe:
            self._check(cancelled)
            if self.backend.platform=="win32":
                os.startfile(url)
            else:
                launcher=shutil.which("xdg-open")
                if not launcher: raise RuntimeError("No xdg-open desktop launcher available")
                subprocess.Popen([launcher,url],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    @staticmethod
    def _browser_executable(name):
        import winreg
        for root in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root,r"Software\Microsoft\Windows\CurrentVersion\App Paths"+"\\"+name) as key:
                    value,_=winreg.QueryValueEx(key,None)
                    value=os.path.expandvars(value.strip('"'))
                    if Path(value).is_absolute() and Path(value).is_file() and Path(value).name.casefold()==name:
                        return value
            except (OSError,AttributeError,TypeError):
                continue
        return None

    def open_artifact(self,path,cancelled):
        self._check(cancelled)
        path=Path(path).resolve()
        if not path.is_file() or path.suffix not in {".txt",".md",".html"}:
            raise ValueError("Generated document was not found or has an unsupported format")
        if self.backend.platform=="win32":
            os.startfile(str(path))
        else:
            launcher=shutil.which("xdg-open")
            if not launcher: raise RuntimeError("No document opener installed")
            subprocess.Popen([launcher,str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
