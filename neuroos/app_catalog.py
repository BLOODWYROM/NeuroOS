"""Discover installed macOS application bundles without guessing app names."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import os
import plistlib
import re

@dataclass(frozen=True)
class InstalledApp:
    name:str
    bundle:str
    aliases:tuple[str,...]
    path:Path


def bundle_info(path):
    path=Path(path)
    if path.suffix.casefold()!=".app" or not path.is_dir():return None
    try:
        info=path/"Contents"/"Info.plist"
        if not info.is_file() or info.stat().st_size>1_000_000:return None
        with info.open("rb") as stream: data=plistlib.load(stream)
        bundle=data.get("CFBundleIdentifier","")
        if not isinstance(bundle,str) or not re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",bundle):return None
        names=tuple(dict.fromkeys(n.strip() for n in (path.stem,data.get("CFBundleDisplayName"),data.get("CFBundleName")) if isinstance(n,str) and n.strip()))
        return InstalledApp(names[0],bundle,names,path)
    except (OSError,ValueError,TypeError,plistlib.InvalidFileException):return None


def roots():
    return (Path("/Applications"),Path.home()/"Applications",Path("/System/Applications"),Path("/System/Library/CoreServices"),Path("/System/Library/CoreServices/Applications"))


def installed_apps(search_roots=None):
    apps={}
    for base in search_roots if search_roots is not None else roots():
        if not base.is_dir():continue
        count=0
        for directory,dirs,_ in os.walk(base,followlinks=False):
            depth=len(Path(directory).relative_to(base).parts)
            for name in list(dirs):
                if name.casefold().endswith(".app"):
                    dirs.remove(name)
                    record=bundle_info(Path(directory)/name)
                    if record:apps[(record.bundle,str(record.path))]=record
                elif depth>=2 or name.startswith("."):
                    dirs.remove(name)
            count+=1
            if count>=500:break
    return list(apps.values())


def match_app(name,apps):
    key=name.removesuffix(".app").casefold()
    matches=[app for app in apps if any(alias.casefold()==key for alias in app.aliases)]
    by_bundle={app.bundle:app for app in matches}
    if len(by_bundle)>1:
        raise ValueError("Multiple installed apps have that name. Use their exact application names from List installed apps.")
    return next(iter(by_bundle.values()),None)
