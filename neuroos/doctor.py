"""Local readiness checks; never contact paid providers or print secrets."""
import http.client
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

def ollama_status(port=11434):
    try:
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=3)
        try:
            conn.request("GET","/api/tags");response=conn.getresponse()
            raw=response.read(1_000_001)
            if response.status!=200 or len(raw)>1_000_000:
                return {"available":False,"installed_models":[]}
            data=json.loads(raw)
            if not isinstance(data,dict) or not isinstance(data.get("models"),list):
                return {"available":False,"installed_models":[]}
            names=[x["name"] for x in data["models"] if isinstance(x,dict) and isinstance(x.get("name"),str)]
            return {"available":True,"installed_models":names[:100]}
        finally:conn.close()
    except (OSError,ValueError,http.client.HTTPException):return {"available":False,"installed_models":[]}

def readiness(port=11434,docker_socket="/var/run/docker.sock"):
    result={}
    for name in ("PIL","cryptography","pypdf","docx","openpyxl","pptx","reportlab","jsonschema"):
        result[name]={"available":importlib.util.find_spec(name) is not None}
    result["ollama"]=ollama_status(port)
    result["docker"]={"available":bool(shutil.which("docker") and Path(docker_socket).is_socket()),"socket":docker_socket}
    result["chromium"]={"available":False}
    try:
        if importlib.util.find_spec("playwright"):
            probe=subprocess.run([sys.executable,"-c","from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(headless=True); b.close(); p.stop()"],capture_output=True,timeout=12)
            result["chromium"]={"available":probe.returncode==0,"note":"Host UI launch probe, not isolated browser image"}
    except (OSError,subprocess.SubprocessError):pass
    result["openai_key"]={"configured":bool(os.environ.get("OPENAI_API_KEY"))}
    result["brave_key"]={"configured":bool(os.environ.get("NEUROOS_BRAVE_API_KEY"))}
    return result
