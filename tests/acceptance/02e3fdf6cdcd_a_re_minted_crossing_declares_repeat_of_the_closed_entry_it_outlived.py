#!/usr/bin/env python3
"""02e3fdf6cdcd — a re-minted crossing declares `repeat_of:` the closed entry it outlived.

WHY (autodebug round 2, live 2026-12-31 17:27): `_register_autodebug_crossing`
skips `--FIXED`/`--OBSOLETE` files when it dedupes by slug, so a crossing that
happens AFTER the janitor closed that slug arrives as a brand-new OPEN file with
no link to the fix it outlived — the 17:27 crossings re-minted the exact slugs
closed at 17:19 and the janitor had to re-triage 7 files it had already disposed
of. The register protocol (skills/core/autodebug) says a repeat of a CLOSED
problem is written as `repeat_of: <that id>` with a body opening
`REGRESSION of <id>`; the mechanical writer now does that.

Locked here:
  A a minted crossing with NO closed namesake is unchanged (no repeat_of);
  B a crossing minted after its namesake was closed declares repeat_of + REGRESSION;
  C an OPEN namesake is still bumped in place (no duplicate file);
  D the closed-entry scan comes AFTER the open-entry bump (no regression of the dedupe).

Deterministic and offline (the register is a temp dir via LONGRUN_DATA_HOME).
Run: python3 tests/acceptance/02e3fdf6cdcd_a_re_minted_crossing_declares_repeat_of_the_closed_entry_it_outlived.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-02e3-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for _k in ("LONGRUN_DATA_HOME", "LONGRUN_DATA_DIR"):
    os.makedirs(os.environ[_k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as AG  # noqa: E402
from longrun.util import paths  # noqa: E402

REG = os.path.join(str(paths.HOME_DIR), "autodebug")
os.makedirs(REG, exist_ok=True)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _mint(sess, slug):
    return AG._register_autodebug_crossing(
        sess, slug, 1, "headline", "symptom", "evidence", "impact",
        "cause", "fix", "ctx", failure_mode="step_repetition")


# ---- A: a fresh crossing has no closed namesake -> no repeat_of ---------------
fresh = _mint("sess-a", "fresh-slug-aaaa1111")
body = open(fresh, encoding="utf-8").read() if fresh else ""
check("A1 a first crossing is written and carries NO repeat_of",
      bool(fresh) and os.path.exists(fresh) and "repeat_of:" not in body, body[:200])
check("A2 a fresh crossing keeps the plain headline (no REGRESSION prefix)",
      body.split("---", 2)[-1].strip().startswith("# headline"), body[:300])

# ---- C: an OPEN namesake is bumped in place, never duplicated -----------------
open1 = _mint("sess-b", "open-slug-bbbb2222")
open2 = _mint("sess-b", "open-slug-bbbb2222")
files = [f for f in os.listdir(REG) if "open-slug-bbbb2222" in f]
check("C1 re-minting an OPEN slug bumps ONE file in place",
      open1 == open2 and len(files) == 1, files)
check("C2 the bumped file counts the occurrences",
      "occurrences: 2" in open(open2, encoding="utf-8").read(),
      open(open2, encoding="utf-8").read()[:300])

# ---- B: the crossing is minted AFTER its namesake was CLOSED ------------------
closed = _mint("sess-c", "closed-slug-cccc3333")
closed_id = [ln.split(": ", 1)[1] for ln in open(closed, encoding="utf-8").read().splitlines()
             if ln.startswith("id: ")][0]
_d, _b = os.path.split(closed)
closed_done = os.path.join(REG, _b[:-3] + "--FIXED-20261231.md")
os.rename(closed, closed_done)
again = _mint("sess-d", "closed-slug-cccc3333")
body2 = open(again, encoding="utf-8").read() if again else ""
check("B1 a crossing after the fix is a NEW file declaring repeat_of",
      bool(again) and os.path.exists(again) and ("repeat_of: %s" % closed_id) in body2,
      body2[:300])
check("B2 its body opens with REGRESSION of <the closed id>",
      ("# REGRESSION of %s " % closed_id) in body2, body2[:300])
check("B3 the closed entry is left untouched",
      os.path.exists(closed_done) and "status: fixed" not in open(closed_done, encoding="utf-8").read())

# ---- D: the source keeps the closed scan AFTER the open-entry bump -------------
import io  # noqa: E402
with io.open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as _f:
    _SRC = _f.read()
_CROSS = _SRC.split("def _register_autodebug_crossing", 1)[1].split("def _register_failed_repeat_autodebug", 1)[0]
check("D1 the open-entry bump is still before the closed-entry scan",
      _CROSS.index("for name in sorted(os.listdir(reg)):") < _CROSS.index("repeat_of = \"\""),
      _CROSS[:200])

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
