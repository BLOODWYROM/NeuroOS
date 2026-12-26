"""Bounded health observations for operator and workspace UI."""
import json
import os
import stat
import time
from pathlib import Path


def worker_status(root,*,operator=False):
    """Lock owns the process; fresh heartbeat confirms its control loop."""
    try:import fcntl
    except ImportError:return {"state":"offline","capabilities":{}}
    root=Path(root)
    state="offline"
    try:
        fd=os.open(root/"worker.lock",os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,"r") as lock:
            if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
                return {"state":"offline","capabilities":{}}
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                state="starting"
    except OSError:
        return {"state":"offline","capabilities":{}}
    if state=="offline":
        return {"state":state,"capabilities":{}}
    try:
        fd=os.open(root/"worker.json",os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,"rb") as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size>16_384:
                raise ValueError("Invalid heartbeat")
            data=json.loads(stream.read(16_385))
        heartbeat=data.get("heartbeat")
        if type(heartbeat) not in (int,float) or not -5<=time.time()-heartbeat<=15:
            return {"state":"unresponsive","capabilities":{}}
        allowed=("computer","computer_runtime","browser","research","sandbox","vision","models","concurrency","direct_stream","mcp","heartbeat")
        if operator:
            allowed+=("computer_image","vision_model")
        return {"state":"online","capabilities":{k:data[k] for k in allowed if k in data}}
    except (OSError,ValueError,AttributeError):
        return {"state":"starting","capabilities":{}}
