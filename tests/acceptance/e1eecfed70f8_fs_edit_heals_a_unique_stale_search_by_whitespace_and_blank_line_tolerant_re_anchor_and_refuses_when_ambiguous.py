#!/usr/bin/env python3
"""e1eecfed70f8 — fs.edit heals a unique stale search by whitespace and blank-line tolerant re-anchor and refuses when ambiguous

WHY (measured 2026-12-31): a model that pasted a block with the WRONG leading
indentation, or with a blank line the file does not have, got `search text not
found` and had to re-read and restate the whole file — a whole round lost per
near-miss. `_heal_search` is the ONE conservative re-anchor: it splits `search`
into its SIGNIFICANT lines (trimmed, blank lines dropped) and rewrites ONLY when
exactly ONE contiguous body block matches. 0 or >1 candidates keep the historical
not-found refusal, and internal whitespace is never normalised, so an exact-match
edit is byte-for-byte unchanged.

  A  wrong indentation + an extra blank line heals: `healed: true`, file changed
  B  the healed block keeps the replacement's OWN indentation
  C  an EXACT match is unchanged: no `healed`, ordinary edit
  D  ZERO candidates keep the not-found refusal (file untouched)
  E  TWO candidates (trimmed-identical) are ambiguous: refused, file untouched
  F  internal whitespace is NOT normalised (a spaced-out search is a real miss)

Deterministic: a temp file inside the repo; no model, no network.
Run: python3 tests/acceptance/e1eecfed70f8_fs_edit_heals_a_unique_stale_search_by_whitespace_and_blank_line_tolerant_re_anchor_and_refuses_when_ambiguous.py
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-e1eecf-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for _d in ("cfg", "sessions", "data"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
from longrun.tools import tools  # noqa: E402

registry._external_tools = lambda: {}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# janitor 2027-01-01 (autodebug 20270101-0507): mint the fixture under the
# gitignored scratch home, never the checkout root (a killed process used to
# leave untracked `.tmp-e1eecf-*` debris in the shared tree).
_SCRATCH = os.path.join(REPO, ".longrun", "scratch")
os.makedirs(_SCRATCH, exist_ok=True)
work = tempfile.mkdtemp(prefix=".tmp-e1eecf-", dir=_SCRATCH)


def edit(text, search, replace, **extra):
    p = os.path.join(work, "target.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    args = {"path": p, "search": search, "replace": replace}
    args.update(extra)
    res = tools.execute("fs.edit", args, run_id="e1eecfed70f8")
    with open(p, encoding="utf-8") as f:
        return res, f.read()


try:
    # A — a near-miss (wrong indent + an extra blank line) heals.
    base = "def f():\n\n    a = 1\n\n    b = 2\n    return a + b\n"
    res, body = edit(base, "    a = 1\n    b = 2", "    a = 10\n    b = 20\n")
    check("A1 the near-miss heals instead of refusing",
          res.get("ok") is True and res.get("healed") is True, res)
    check("A2 the edit really landed",
          res.get("changed") is True and "a = 10" in body and "b = 20" in body, body)
    # B — the healed block carries the replacement's OWN indentation.
    check("B1 the surrounding lines are intact and the block re-indented",
          body == "def f():\n\n    a = 10\n    b = 20\n    return a + b\n", body)

    # C — an EXACT match is unchanged: no heal, ordinary edit.
    res, body = edit(base, "    a = 1\n\n    b = 2",
                     "    a = 100\n\n    b = 200")
    check("C1 an exact match does not report a heal",
          res.get("ok") is True and not res.get("healed"), res)
    check("C2 the exact edit landed byte-for-byte",
          "    a = 100\n\n    b = 200" in body, body)

    # D — ZERO candidates: the not-found refusal, file untouched.
    res, body = edit(base, "zzz = 1\nqqq = 2", "nope")
    check("D1 zero candidates keep the not-found refusal",
          res.get("ok") is False and "not found" in str(res.get("error", "")), res)
    check("D2 the file is untouched on a miss", body == base, body)

    # E — TWO trimmed-identical blocks are ambiguous: refused, untouched.
    dup = "    a = 1\n    b = 2\n    x = 9\n    a = 1\n    b = 2\n"
    res, body = edit(dup, "a = 1\nb = 2", "    a = 10\n    b = 20\n")
    check("E1 an ambiguous re-anchor is refused, not guessed",
          res.get("ok") is False and "not found" in str(res.get("error", "")), res)
    check("E2 the file is untouched when the re-anchor is ambiguous",
          body == dup, body)

    # F — internal whitespace is never normalised.
    res, body = edit("    a = 1\n    b = 2\n", "a  =  1\nb = 2", "x")
    check("F1 a spaced-out search is a real miss (no whitespace normalisation)",
          res.get("ok") is False and "not found" in str(res.get("error", "")), res)
finally:
    shutil.rmtree(work, ignore_errors=True)

print("\n---\ne1eecfed70f8: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
