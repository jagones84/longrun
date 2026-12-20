#!/usr/bin/env python3
"""8cfb173d462b — a TRUNCATED `fs.read` says HOW to continue.

Source (context-engineering survey 2026, Arize "Context management in agent
harnesses" + the Pi/OpenClaw read tool it documents): the best harnesses do not
just cut content — they cut "in a way that hints at what else can be accessed".
Pi reads with a hard cap and appends an explicit continuation nudge to every
head-truncated read ("[Showing lines 1-2000 of 50000. Use offset=2001 to
continue.]").

Longrun's default `fs.read` (no `start_line`) returned a byte prefix plus
`truncated: true` and NOTHING else — no total size, no resume line — so the model
had to GUESS a line number to read on (and the prefix can end mid-line). The
range path already carried the bounds; the default path carries them now via
`_read_continuation`: `total_bytes`, `next_start_line` and a one-line `hint` that
the observation renders.

  A  a small read is unchanged (no `hint`, `truncated` false)
  B  a truncated read names the total, the next line and a hint
  C  a file of EXACTLY the cap is NOT truncated (exact detection)
  D  resuming with `start_line=next_start_line` walks the whole file to the end
  E  the observation the model reads carries the continuation hint

Deterministic and offline: a real temp file, no server, no model, no network.
Run: python3 tests/acceptance/8cfb173d462b_read_continuation.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="v1395-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("sessions", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.tools import tools as T  # noqa: E402
from longrun.tools import registry  # noqa: E402

# The temp file is outside the repo, so give `fs.read` the temp dir as its root.
_orig_spec = registry.tool_spec


def _spec(name):
    if name == "fs.read":
        return {"roots": [TMP]}
    return _orig_spec(name)


registry.tool_spec = _spec

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _write(text):
    p = os.path.join(TMP, "f.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


CAP = 100

# ── A · a small read is unchanged ────────────────────────────────────────────
small = "alpha\nbeta\n"
p = _write(small)
res = T._fs_read({"path": p, "max_bytes": CAP}, None)
check("A1 a small read is ok and not truncated",
      res.get("ok") and res.get("truncated") is False, res.get("truncated"))
check("A2 a small read carries no continuation hint", "hint" not in res and "next_start_line" not in res)

# ── B · a truncated read names total, next line and a hint ───────────────────
big = "".join("line %04d\n" % i for i in range(40))     # ~440 bytes > CAP
p = _write(big)
res = T._fs_read({"path": p, "max_bytes": CAP}, None)
check("B1 a big read is truncated", res.get("truncated") is True)
content = res.get("content") or ""
check("B2 total_bytes is the real file size",
      res.get("total_bytes") == os.path.getsize(p), (res.get("total_bytes"), os.path.getsize(p)))
check("B3 next_start_line resumes after the returned whole lines",
      res.get("next_start_line") == content.count("\n") + 1, res.get("next_start_line"))
check("B4 the hint names the resume line",
      "start_line=%d" % res["next_start_line"] in (res.get("hint") or ""), res.get("hint"))

# ── C · a file of EXACTLY the cap is NOT truncated (exact detection) ─────────
exact = "x" * CAP
p = _write(exact)
res = T._fs_read({"path": p, "max_bytes": CAP}, None)
check("C1 a file of exactly the cap is not truncated", res.get("truncated") is False, res.get("truncated"))
check("C2 no continuation hint when nothing is cut", "hint" not in res)

# ── D · resuming walks the whole file to the end ─────────────────────────────
p = _write(big)
seen, start, guard = [], 1, 0
while guard < 50:
    guard += 1
    r = T._fs_read({"path": p, "max_bytes": CAP, "start_line": start}, None)
    seen.append(r.get("content") or "")
    if not r.get("truncated"):
        break
    start = r.get("next_start_line", start + 1)
whole = "".join(seen)
check("D1 the resumed walk reaches the last line",
      "line 0039\n" in whole, whole[-40:])
check("D2 the walk terminated (a resume pointer advanced)",
      guard < 50, guard)

# ── E · the observation the model reads carries the hint ─────────────────────
p = _write(big)
res = T._fs_read({"path": p, "max_bytes": CAP}, None)
obs = T.observation(dict(res, tool="fs.read"))
check("E1 the observation renders the continuation hint",
      "continue with start_line=" in obs, obs[:200])

# ── F · the hint hands back the WHOLE resume call (2026-12-20) ──────────────
# Measured on session `architect`: the model resumed a truncated read with a
# TINY explicit max_bytes (200) of its own choosing, then repeated that same
# call verbatim 31 times. The old hint named only the resume LINE, so a weak
# reader kept its own bad window and never learned the cheap route existed.
# The hint now spells the full resume call — start_line AND max_bytes omitted,
# with the configured default named — so the right call is the written one.
p = _write(big)
res = T._fs_read({"path": p, "max_bytes": CAP}, None)
hint = res.get("hint") or ""
check("F1 the hint spells the full resume call (max_bytes omitted)",
      "continue with start_line=%d, max_bytes omitted" % res["next_start_line"] in hint,
      hint)
check("F2 the hint names the configured default, not a hardcoded number",
      ("default %d" % int(T.ctx_limits.get("fs_read_max_bytes"))) in hint, hint)
r2 = T._fs_read({"path": p, "start_line": res["next_start_line"]}, None)
check("F3 resuming with ONLY start_line (max_bytes omitted) returns the rest whole",
      r2.get("truncated") is False and "line 0039\n" in (r2.get("content") or ""),
      (r2.get("truncated"), (r2.get("content") or "")[-30:]))

print("---")
ok = len(CHECKS) - len(FAILED)
print("8cfb173d462b: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
