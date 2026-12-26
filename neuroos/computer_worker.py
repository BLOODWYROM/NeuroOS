"""Guest-only desktop controller. Invoked in a fresh networkless OCI guest."""
import base64
import io
import json
import os
import stat
import subprocess
import sys
import time


def start(*args):
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=None if os.environ.get("FLOKI_VM_BOOT") else subprocess.DEVNULL,
                            start_new_session=True)


def xdo(*args, text=None):
    return subprocess.run(["xdotool", *map(str,args)], input=text, capture_output=True,
                          check=True, timeout=6).stdout


def capture():
    from PIL import ImageGrab
    image = ImageGrab.grab(xdisplay=":96")
    buf = io.BytesIO()
    image.save(buf, "PNG", compress_level=2)
    if buf.tell()>1_950_000:
        raise ValueError("Screen too large")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def application(name):
    commands = {
        "terminal": ["xterm","-title","Floki terminal","-geometry","94x25+44+50",
                     "-fa","DejaVu Sans Mono","-fs","12","-bg","#132032","-fg","#edf5ff",
                     "-xrm","XTerm*cursorBlink:false","-e","/bin/sh"],
        "editor": ["xedit","-geometry","770x470+190+135"],
        "calculator": ["xcalc","-geometry","340x390+660+140"],
    }
    start(*commands[name])


def perform(cmd):
    action = cmd["action"]
    if action == "launch":
        application(cmd["app"])
        time.sleep(.25)
    elif action in ("click","drag","scroll","move"):
        xdo("mousemove",cmd["x"],cmd["y"])
        if action=="click":
            xdo("click","--repeat",cmd["count"],cmd["button"])
        elif action=="drag":
            xdo("mousedown",1)
            try:
                time.sleep(.06)
                xdo("mousemove",cmd["end_x"],cmd["end_y"])
                time.sleep(.08)
            finally:
                xdo("mouseup",1)
        elif action=="scroll":
            xdo("click","--repeat",abs(cmd["steps"]),4 if cmd["steps"]<0 else 5)
    elif action=="type":
        xdo("type","--clearmodifiers","--delay",2,"--file","-",text=cmd["text"].encode())
    elif action=="key":
        xdo("key","--clearmodifiers",cmd["key"])
    elif action=="read":
        fd=os.open("/workspace/"+cmd["name"],os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY)
        with os.fdopen(fd,"rb") as file:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Not a regular file")
            data=file.read(500_001)
        if len(data)>500_000:
            raise ValueError("File too large")
        return {"file":base64.b64encode(data).decode("ascii")}
    elif action=="put":
        with open("/workspace/"+cmd["name"],"xb") as file:
            file.write(base64.b64decode(cmd["file"],validate=True))
        return {"saved":True}
    elif action!="view":
        raise ValueError("Unknown operation")
    if action!="view":
        time.sleep(.09)
    return {"png":capture()}


def main():
    os.environ.update(DISPLAY=":96", HOME="/tmp", USER="floki", LOGNAME="floki",
                      LC_ALL="C.UTF-8", XDG_RUNTIME_DIR="/tmp/runtime", PS1="floki $ ")
    os.chdir("/workspace")
    os.mkdir("/tmp/runtime",0o700)
    os.mkdir("/tmp/.X11-unix",0o700)
    display=start("Xvfb",":96","-screen","0","1120x700x24","-nolisten","tcp","-noreset",
                  "-extension","MIT-SHM")
    for _ in range(100):
        if display.poll() is not None:
            raise RuntimeError("Display failed")
        try:
            if xdo("getdisplaygeometry").strip()==b"1120 700":
                break
        except subprocess.CalledProcessError:
            time.sleep(.05)
    else:
        raise RuntimeError("Display unavailable")
    wm=start("openbox","--sm-disable")
    if os.environ.get("FLOKI_VM_BOOT"):
        for _ in range(90):
            if wm.poll() is not None:
                raise RuntimeError("Window manager exited before terminal launch")
            try:
                xdo("get_num_desktops")
                break
            except subprocess.CalledProcessError:
                time.sleep(.1)
    time.sleep(.35)
    application("terminal")
    for _ in range(80):
        try:
            if b"Floki terminal" in xdo("getactivewindow","getwindowname"):
                break
        except subprocess.CalledProcessError:
            pass
        time.sleep(.08)
    else:
        raise RuntimeError("Terminal unavailable")
    if wm.poll() is not None:
        raise RuntimeError("Window manager unavailable")
    capture()
    print(json.dumps({"kind":"ready","boot":os.environ.get("FLOKI_VM_BOOT")}),flush=True)
    while line:=sys.stdin.buffer.readline(900_000):
        try:
            result=perform(json.loads(line))
        except (OSError,KeyError,ValueError,subprocess.SubprocessError):
            result={"error":"Desktop operation failed. Inspect the screen before retrying."}
        print(json.dumps(result),flush=True)


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        if os.environ.get("FLOKI_VM_BOOT"):
            print(type(error).__name__,str(error)[:150],file=sys.stderr,flush=True)
        print(json.dumps({"kind":"startup_error","error":type(error).__name__+" "+str(error)[:150]}),flush=True)
        raise
