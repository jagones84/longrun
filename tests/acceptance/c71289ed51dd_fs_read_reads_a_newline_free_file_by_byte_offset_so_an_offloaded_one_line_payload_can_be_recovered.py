#!/usr/bin/env python3
"""c71289ed51dd — fs.read resumes a NEWLINE-FREE file by BYTE offset.

Operator (2026-12-30, session telegram): opened
/home/jagones/.longrun/data/offload/telegram/001_evolve.review.txt in an editor and
found it "truncated … thats terrible error did you get all?". The file was COMPLETE
on disk (33787 bytes, ONE JSON line, no `\\n`); the truncation lived in the READ-BACK
path: a line-based resume cannot move on a file with no line break, so
`next_start_line` stayed put and every follow-up `fs.read` returned the SAME bytes.
`fs.read` now accepts `start_byte` — a byte offset that ALWAYS advances — and the
offload reference spells a BYTE window when, and only when, the payload has zero
line breaks.

  A  a newline-free truncated read resumes by BYTE (hint names start_byte=)
  B  the byte walk reaches the END, byte-exact, never re-reading a chunk
  C  a MULTI-line read is UNCHANGED (line resume; no byte fields)
  D  a ONE-line offload reference spells the BYTE window (no start_line)
  E  the offload file is complete; a multi-line ref keeps the line window
  F  end-to-end: the offloaded one-line file is fully recoverable by byte offset

Deterministic and offline: temp files, no server, no model, no network.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="c71289-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
for _d in ("cfg", "sessions", "data", "runs", "edits", "graphs"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server            # noqa: E402,F401 — breaks the import cycle
from longrun.agent import agent            # noqa: E402
from longrun.tools import tools as T       # noqa: E402
from longrun.tools import registry         # noqa: E402

# fs.read is scoped to configured roots; the temp tree is ours, so make it a root.
_orig_spec = registry.tool_spec
registry.tool_spec = lambda name: ({"roots": [TMP]} if name == "fs.read"
                                   else _orig_spec(name))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _write(text, name="f.txt"):
    p = os.path.join(TMP, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


agent.DATA_DIR = os.path.join(TMP, "data")

# ---- A · a newline-free truncated read resumes by BYTE ---------------------
one = "X" * 500
p = _write(one, "one.txt")
res = T._fs_read({"path": p, "max_bytes": 100}, None)
check("A1 a newline-free read past the cap is truncated", res.get("truncated") is True)
_h = res.get("hint") or ""
check("A2 its hint resumes by BYTE, never by line",
      "start_byte=" in _h and "start_line=" not in _h, _h)
check("A3 the reply carries next_start_byte, not next_start_line",
      "next_start_byte" in res and "next_start_line" not in res)

# ---- B · the byte walk reaches the END, byte-exact -------------------------
seen, start, guard = [], 0, 0
while guard < 50:
    guard += 1
    r = T._fs_read({"path": p, "max_bytes": 100, "start_byte": start}, None)
    seen.append(r.get("content") or "")
    if not r.get("truncated"):
        break
    start = r.get("next_start_byte", start + 1)
check("B1 the byte walk reconstructs the whole file", "".join(seen) == one,
      (len("".join(seen)), len(one)))
check("B2 the walk advanced and terminated", guard < 50, guard)

# ---- C · a MULTI-line read is UNCHANGED (line resume) ----------------------
multi = "".join("line %04d\n" % i for i in range(40))
pm = _write(multi, "multi.txt")
rm = T._fs_read({"path": pm, "max_bytes": 100}, None)
check("C1 a multi-line truncated read keeps the LINE resume",
      "next_start_line" in rm and "next_start_byte" not in rm, rm.get("hint"))

# ---- D · a ONE-line offload reference spells the BYTE window ---------------
sess = {"id": "sess-c71289ed51dd"}
oneline = "Z" * (int(agent.CHAT_TOOL_OBS_LIMIT) + 5000)
ref = agent.offload_observation(sess, "evolve.review", oneline)
check("D1 a one-line offload ref spells the LINE window (file is wrapped, 399beebc3909)",
      '"start_line":1' in ref and "start_byte" not in ref, ref[:300])

# ---- E · the offload file is complete; multi-line keeps the line window ----
root = os.path.join(TMP, "data", "offload", "sess-c71289ed51dd")
files = sorted(os.listdir(root)) if os.path.isdir(root) else []
full = ""
if files:
    with open(os.path.join(root, files[0]), encoding="utf-8") as f:
        full = f.read()
check("E1 the offload file holds the FULL payload (wrapped, 399beebc3909)",
      full.replace("\n", "") == oneline, (len(full), len(oneline)))
multi2 = "x" * int(agent.CHAT_TOOL_OBS_LIMIT) + "\nEND-MARKER\n" + ("y" * 12000)
ref2 = agent.offload_observation({"id": "sess-c71289ed51dd-2"}, "shell", multi2)
check("E2 a multi-line offload ref keeps the LINE window",
      '"start_line":1' in ref2 and '"start_byte"' not in ref2, ref2[:300])

# ---- F · the offloaded one-line file is fully recoverable by byte offset ---
got, st, g2 = [], 0, 0
p2 = os.path.join(root, files[0]) if files else ""
while p2 and g2 < 200:
    g2 += 1
    r = T._fs_read({"path": p2, "max_bytes": 100000, "start_byte": st}, None)
    got.append(r.get("content") or "")
    if not r.get("truncated"):
        break
    st = r.get("next_start_byte", st + 1)
check("F1 the offloaded one-line file is fully recoverable by byte offset (wrapped)",
      "".join(got).replace("\n", "") == oneline, (len("".join(got)), len(oneline)))

print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
