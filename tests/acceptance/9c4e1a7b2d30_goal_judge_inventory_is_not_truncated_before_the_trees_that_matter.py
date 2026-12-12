#!/usr/bin/env python3
"""9c4e1a7b2d30 — the goal judge's file inventory must reach config/ and webui/.

`plan/goal.py::_check_judge` builds the ONLY view of the workspace an
independent judge ever gets: a bounded list of relative paths. Before this pin
the budget was 200 entries counted GLOBALLY across the whole `os.walk`:

    for root, _dirs, names in os.walk(ws or "."):
        for n in names[:200]:
            files.append(...)
        if len(files) > 200:      # <-- global cut
            break

`os.walk` yields the root first, then descends in directory order. In this repo
`src/Matrix/` alone holds 14 sub-directories, so the 200-entry budget was
consumed before the walk ever reached `config/` or `webui/`. Measured on the
real checkout: `config/ present: False`, `webui/ present: False`.

The judge then answered "src/longrun/agent/subagent.py and
config/subagents.yaml are not present" — about files that exist. A goal could
never verify, no matter how complete the work was.

Contract pinned here:
  A) the inventory reaches EVERY top-level source tree of the repo
     (src/, config/, webui/), not just the first ones the walk happens to enter
  B) the inventory stays BOUNDED: it is a summary, not a full filesystem dump
  C) build/VCS noise (.git, node_modules, __pycache__, .venv) is skipped, so a
     checkout with a large ignored tree cannot starve the real sources

Deterministic: builds a throwaway tree, no model, no network.
Run: python3 tests/acceptance/9c4e1a7b2d30_goal_judge_inventory_is_not_truncated_before_the_trees_that_matter.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import goal as G  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def build_workspace():
    """A checkout shaped like this repo: one huge tree, then the ones that matter.

    `src/Matrix/` holds enough files to eat a global budget on its own, exactly
    as the real repo does. `.git/` holds far more, to prove the skip works.
    """
    ws = tempfile.mkdtemp(prefix="sf-judge-inv-")
    layout = {
        ".git/objects": 400,
        "src/Matrix/integrations": 120,
        "src/Matrix/orchestrate": 120,
        "src/longrun/agent": 6,
        "config": 8,
        "webui/assets/app": 9,
        "node_modules/dep": 300,
        "__pycache__": 50,
    }
    for rel, n in layout.items():
        d = os.path.join(ws, rel)
        os.makedirs(d, exist_ok=True)
        for i in range(n):
            with open(os.path.join(d, "f%03d.py" % i), "w", encoding="utf-8") as f:
                f.write("# filler\n")
    # the real files a judge must be able to name
    for rel in ("src/longrun/agent/subagent.py",
                "config/subagents.yaml",
                "config/routing.yaml",
                "webui/assets/app/04-toolcards.js"):
        p = os.path.join(ws, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write("# real\n")
    return ws


WS = build_workspace()
FILES = G._judge_file_inventory(WS)
REL = [f.replace(os.sep, "/") for f in FILES]

# ---- A) every top-level source tree is reachable ----------------------------
check("A0 the inventory is not empty", len(REL) > 0, "%d entries" % len(REL))
for tree in ("src/", "config/", "webui/"):
    check("A1 the inventory reaches %s" % tree,
          any(r.startswith(tree) for r in REL),
          "%d entries under %s" % (sum(1 for r in REL if r.startswith(tree)), tree))
check("A2 the specific files the judge accused are present",
      all(any(r.endswith(tail) for r in REL) for tail in
          ("agent/subagent.py", "config/subagents.yaml", "config/routing.yaml",
           "04-toolcards.js")),
      [r for r in REL if r.endswith(("subagent.py", "subagents.yaml", "04-toolcards.js"))][:4])

# ---- B) still bounded ------------------------------------------------------
check("B1 the inventory stays bounded (a summary, not a dump)",
      len(REL) <= G.JUDGE_INVENTORY_MAX, "%d <= %d" % (len(REL), G.JUDGE_INVENTORY_MAX))

# ---- D) a CITED path is never hidden by the bound --------------------------
# The decisive case: a repo whose walk budget is exhausted far from the cited
# files. The judge must still be handed them, because the artefact layer already
# proved they exist.
_BIG = tempfile.mkdtemp(prefix="sf-judge-cited-")
# Enough DISTINCT directories that the breadth-first walk spends its whole
# budget before it descends to the cited path — exactly the real repo, where
# `.agent` (173) and `skills` (107) hold hundreds of distinct sub-directories.
for _i in range(80):
    _d = os.path.join(_BIG, ".agent", "part%02d" % _i)
    os.makedirs(_d, exist_ok=True)
    for _j in range(12):
        open(os.path.join(_d, "f%02d.py" % _j), "w", encoding="utf-8").write("#x\n")
_CITED = "src/deep/agent/subagent.py"
os.makedirs(os.path.dirname(os.path.join(_BIG, _CITED)), exist_ok=True)
open(os.path.join(_BIG, _CITED), "w", encoding="utf-8").write("# real\n")

_without = [x.replace(os.sep, "/") for x in G._judge_file_inventory(_BIG)]
_with = [x.replace(os.sep, "/") for x in
         G._judge_file_inventory(_BIG, must_include=[_CITED])]
check("D1 a tight budget can lose a cited path (the bug this guards)",
      _CITED not in _without,
      "cited path in plain inventory: %s" % (_CITED in _without))
check("D2 a CITED path is always handed to the judge, however tight the budget",
      _CITED in _with, _CITED)
check("D3 must_include does not break the bound",
      len(_with) <= G.JUDGE_INVENTORY_MAX, "%d <= %d" % (len(_with), G.JUDGE_INVENTORY_MAX))

# ---- C) build/VCS noise is skipped ----------------------------------------
for noise in (".git/", "node_modules/", "__pycache__/"):
    check("C1 the inventory skips %s" % noise,
          not any(r.startswith(noise) for r in REL),
          "%d leaked" % sum(1 for r in REL if r.startswith(noise)))

_BAD = RESULTS.count(False)
print("\n%d/%d checks passed%s" % (len(RESULTS) - _BAD, len(RESULTS),
                                  "" if not _BAD else " — FAILED"))
sys.exit(1 if _BAD else 0)
