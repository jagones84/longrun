#!/usr/bin/env python3
"""399beebc3909 — offloaded single-line payloads are readable on disk.

A long single-line observation (e.g. a 33k-char minified JSON evolve.review
result) was written verbatim to data/offload: intact, but it LOOKED truncated
in an editor and could not be read back by line. The writer now reformats
ONLY that shape, losslessly:

  * single-line JSON (dict/list) -> pretty-printed (json.loads(file) ==
    the original object), and the reference advertises a start_line window;
  * single-line non-JSON -> hard-wrapped at 200 chars (removing the inserted
    newlines restores the exact payload);
  * multi-line payloads -> byte-identical (readers may expect them raw).

Run: python3 tests/acceptance/399beebc3909_offloaded_single_line_payloads_are_readable_on_disk.py
"""
import glob
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-399beebc3909-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as _srv  # noqa: E402,F401  (import order, see 5d67732eaa00)
from longrun.agent import agent  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


agent.DATA_DIR = os.path.join(TMP, "data")
SID = "sess-399beebc3909"


def offload(tool, payload):
    before = set(glob.glob(os.path.join(agent.DATA_DIR, "offload", SID, "*.txt")))
    ref = agent.offload_observation({"id": SID}, tool, payload)
    after = sorted(set(glob.glob(os.path.join(agent.DATA_DIR, "offload", SID, "*.txt"))) - before)
    check("setup: exactly one new offload file for %s" % tool, len(after) == 1, after)
    body = open(after[0], encoding="utf-8").read() if after else ""
    return ref, body


# ---- A) single-line JSON: pretty-printed, lossless round-trip --------------
obj = {"tool": "evolve.review", "items": [{"id": "i%04d" % i, "ok": True,
        "summary": "x" * 40} for i in range(120)], "total": 120}
payload = json.dumps(obj, separators=(",", ":"))
check("A0 setup: payload is one long line", "\n" not in payload and len(payload) > 2000,
      len(payload))
ref, body = offload("evolve.review", payload)
check("A1 the file is multi-line (readable by line)", body.count("\n") > 50,
      body.count("\n"))
check("A2 json.loads(file) == the original object (lossless)",
      json.loads(body) == obj, len(body))
check("A3 the reference advertises a start_line window",
      '"start_line":1' in ref, ref[:200])
check("A4 the reference does NOT advertise byte-offset recovery",
      "start_byte" not in ref, ref[:200])

# ---- B) single-line non-JSON: hard-wrapped, exactly reversible -------------
blob = "".join("seg%04d-" % i + "y" * 30 for i in range(150))
check("B0 setup: blob is one long non-JSON line", "\n" not in blob and len(blob) > 2000,
      len(blob))
ref2, body2 = offload("shell", blob)
check("B1 the file is wrapped at <=200 chars per line",
      all(len(ln) <= 200 for ln in body2.splitlines()),
      max(len(ln) for ln in body2.splitlines()))
check("B2 removing the inserted newlines restores the payload exactly",
      body2.replace("\n", "") == blob, len(body2))
check("B3 the reference advertises a start_line window", '"start_line":1' in ref2,
      ref2[:200])

# ---- C) multi-line payload: byte-identical ---------------------------------
multi = "line one\n" + ("a" * 5000) + "\nEND-MARKER\n" + ("b" * 3000) + "\n"
ref3, body3 = offload("shell", multi)
check("C1 a multi-line payload is written byte-identical", body3 == multi, len(body3))

# ---- D) short single-line payload: untouched -------------------------------
short = json.dumps({"a": 1}, separators=(",", ":"))
ref4, body4 = offload("shell", short)
check("D1 a short one-liner is written verbatim", body4 == short, repr(body4))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
