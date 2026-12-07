#!/usr/bin/env python3
"""69d14c050674 — `glob.list` says when it capped, and how to see more.

Same class as 8cfb173d462b, one tool over. A 2026 context-engineering survey (Arize)
names "truncating content in a way that hints at what else can be accessed" as
what the best harnesses do; the Pi/OpenClaw read tool prints a continuation line.
`glob.list` capped at `limit` (default 200, max 2000) and silently DROPPED every
match past it — `count` was the number RETURNED, so the model read "200 files" as
"all the files". A big repo matches far more than 200 for a pattern like `**/*.py`.

  A  a pattern under the cap is unchanged (no `truncated`, no `hint`)
  B  a pattern OVER the cap reports `truncated` + a `hint` naming `limit`
  C  EXACTLY the cap is not truncated (no match was dropped)
  D  raising `limit` above the match count returns them all, uncapped
  E  the observation the model reads renders the hint

Deterministic and offline: a real temp tree, no server, no model, no network.
Run: python3 tests/acceptance/69d14c050674_glob_cap_signal.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="v1396-")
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

_orig_spec = registry.tool_spec


def _spec(name):
    if name == "glob":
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


TREE = os.path.join(TMP, "tree")
os.makedirs(TREE, exist_ok=True)


def _seed(n):
    for i in range(n):
        with open(os.path.join(TREE, "f%04d.txt" % i), "w", encoding="utf-8") as f:
            f.write("x")


# ── A · a pattern under the cap is unchanged ─────────────────────────────────
_seed(5)
res = T._glob({"pattern": "*.txt", "root": TREE, "limit": 50}, None)
check("A1 a small match set is ok", res.get("ok") is True)
check("A2 count is the number of matches", res.get("count") == 5, res.get("count"))
check("A3 no truncation signal under the cap",
      "truncated" not in res and "hint" not in res)

# ── B · a pattern OVER the cap reports it ────────────────────────────────────
_seed(25)   # f0000..f0024 → the tree holds 25 files
res = T._glob({"pattern": "*.txt", "root": TREE, "limit": 10}, None)
check("B1 an over-cap match set is truncated", res.get("truncated") is True)
check("B2 count is the cap, not the total", res.get("count") == 10, res.get("count"))
check("B3 the hint names `limit`",
      "limit" in (res.get("hint") or ""), res.get("hint"))
check("B4 the files list is exactly the cap", len(res.get("files") or []) == 10)

# ── C · a limit at/above the match count is not truncated ────────────────────
res = T._glob({"pattern": "*.txt", "root": TREE, "limit": 25}, None)
check("C1 a limit equal to the match count is not truncated",
      res.get("truncated") is not True and res.get("count") == 25, res.get("count"))

# ── D · raising the limit returns them all ───────────────────────────────────
res = T._glob({"pattern": "*.txt", "root": TREE, "limit": 100}, None)
check("D1 a higher limit returns every match, uncapped",
      res.get("count") == 25 and res.get("truncated") is not True, res.get("count"))

# ── E · the observation renders the hint ─────────────────────────────────────
res = T._glob({"pattern": "*.txt", "root": TREE, "limit": 10}, None)
obs = T.observation(dict(res, tool="glob"))
check("E1 the observation renders the truncation hint",
      "narrow the pattern" in obs, obs[:200])

print("---")
ok = len(CHECKS) - len(FAILED)
print("69d14c050674: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
