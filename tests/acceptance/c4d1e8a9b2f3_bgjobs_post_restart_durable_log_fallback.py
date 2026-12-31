#!/usr/bin/env python3
"""c4d1e8a9b2f3 — pin autodebug 20261230-1445: bgjob handle survives restart via durable log.

2027-01-01: this file was created (by hand) under the id `a1b2c3d4e5f6`, which
another acceptance file already owned, and the collision guard failed the whole
battery. It now carries its own id; `scripts/new_test.py` refuses to mint an id
that is already in use.
"""
import os, sys, tempfile, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from longrun.tools import bgjobs
tmp = tempfile.mkdtemp()
bgjobs.LOG_DIR = tmp
job = "bg-1798641296-e3a5"
with open(bgjobs._path(job), "w") as f:
    f.write("hello durable\nsecond line\n")
with open(bgjobs._meta_path(job), "w") as f:
    json.dump({"job": job, "pid": 999999999, "cmd": "echo hi", "cwd": tmp, "started": 1798641296}, f)
bgjobs._JOBS.clear()
st = bgjobs.status(job)
assert st.get("ok") is True, st
assert st.get("post_restart") is True, st
assert "hello durable" in st.get("tail", ""), st
assert st.get("command") == "echo hi", st
rd = bgjobs.read(job, cursor=0)
assert rd.get("ok") is True and rd.get("post_restart") is True, rd
assert "hello durable" in str(rd.get("events")), rd
missing = bgjobs.status("bg-1-nope")
assert missing.get("ok") is False, missing
print("PASS bgjobs post-restart durable fallback")
