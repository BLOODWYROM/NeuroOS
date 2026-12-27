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
            allowed+=("computer_image","vision_model","default_model","model_port","sandbox_image","browser_image","browser_policy")
        return {"state":"online","capabilities":{k:data[k] for k in allowed if k in data}}
    except (OSError,ValueError,AttributeError):
        return {"state":"starting","capabilities":{}}


def latency_metrics(db):
    """Workspace-only server timings from the latest 100 durable job records."""
    from datetime import datetime
    from math import ceil
    from statistics import median

    samples = {"queue_to_claim": [], "chat_to_first_delta": [], "chat_to_answer": [],
               "tools_to_delivery": []}
    # Indexed lookups avoid loading event bodies, model output or attachments.
    rows = db.execute("""
        SELECT j.created, j.updated, j.status, j.direct_chat,
          (SELECT e.at FROM work_events e WHERE e.job_id=j.id AND e.kind='running'
           ORDER BY e.seq LIMIT 1) AS claimed,
          (SELECT e.at FROM work_events e WHERE e.job_id=j.id AND e.kind='answer_delta'
           ORDER BY e.seq LIMIT 1) AS first_delta
        FROM jobs j ORDER BY j.created DESC LIMIT 100""")
    for row in rows:
        def record(name, end):
            if not end:
                return
            ms = (datetime.fromisoformat(end) - datetime.fromisoformat(row["created"])).total_seconds() * 1000
            if ms >= 0:
                samples[name].append(ms)

        record("queue_to_claim", row["claimed"])
        if row["direct_chat"]:
            record("chat_to_first_delta", row["first_delta"])
            if row["status"] == "answered":
                record("chat_to_answer", row["updated"])
        elif row["status"] == "delivered":
            record("tools_to_delivery", row["updated"])

    result = {}
    for name, durations in samples.items():
        count = len(durations)
        result[name] = {
            "count": count,
            "median": round(median(durations), 1) if count else None,
            "p95": round(sorted(durations)[ceil(.95 * count) - 1], 1) if count else None,
        }
    return result
