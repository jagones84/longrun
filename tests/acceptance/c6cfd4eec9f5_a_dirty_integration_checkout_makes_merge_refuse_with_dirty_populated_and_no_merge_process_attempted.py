#!/usr/bin/env python3
"""c6cfd4eec9f5 — a DIRTY integration checkout makes merge() refuse, with `dirty` populated.

Measured defect (2026-12-11, subjob J168.1): `merge()` had NO dirty precheck. Against a
shared checkout holding uncommitted changes, `git merge --no-ff` answers `would be
overwritten by merge`, and the caller was told "merge conflict integrating '<name>' —
aborted, tree unchanged". There was no content clash at all: agents then spent turns
hunting a conflict that did not exist, and every retry dirtied the same tree again.

The fix refuses BEFORE anything happens: `status --porcelain --untracked-files=no` is
read first, and a non-empty answer returns `{ok:False, dirty:[…]}` without tearing a
restore point and **without ever starting a merge**. That last part is the assertion
that matters — a refusal that still ran git would be a different (worse) bug.

Deterministic and offline: throwaway `git init` repos under a temp dir, no network, no
model, no service. `evolution` is pointed at them with its OWN env seams
(`LONGRUN_EVO_REPO` / `_ROOT` / `_MERGE` / `_ENABLED`), so nothing real is touched.
"""
import os
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


def git(*argv, cwd=None):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


TMP = tempfile.mkdtemp(prefix="evo-dirty-")
SHARED = os.path.join(TMP, "shared")
EVO_ROOT = os.path.join(TMP, "evo")
os.makedirs(SHARED)
os.makedirs(EVO_ROOT)

for a in (("init",), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
          ("checkout", "-b", "trunk")):
    git(*a, cwd=SHARED)
with open(os.path.join(SHARED, "a.txt"), "w", encoding="utf-8") as f:
    f.write("one\n")
git("add", "a.txt", cwd=SHARED)
git("commit", "-m", "init", cwd=SHARED)

# The experiment MUST be `evo/<name>` (EVO_PREFIX) and its worktree MUST live at
# `<worktrees_root>/evo-<name>` — `_worktree_path` derives the second from the first.
NAME = "dirtycheck"
WT = os.path.join(EVO_ROOT, "evo-" + NAME)
r = git("worktree", "add", "-b", "evo/" + NAME, WT, cwd=SHARED)
check("A0 an experiment worktree exists at evo-<name>", r.returncode == 0, r.stderr[:200])
with open(os.path.join(WT, "b.txt"), "w", encoding="utf-8") as f:
    f.write("two\n")
git("add", "b.txt", cwd=WT)
# merge() refuses a tip that is not an `evo(<name>):` commit — write exactly that.
git("commit", "-m", "evo(%s): add b" % NAME, cwd=WT)

# Point the controller at the fixture: these env seams exist exactly for the battery.
os.environ["LONGRUN_EVO_REPO"] = SHARED
os.environ["LONGRUN_EVO_ROOT"] = EVO_ROOT
os.environ["LONGRUN_EVO_MERGE"] = "trunk"
os.environ["LONGRUN_EVO_BASE"] = "trunk"
os.environ["LONGRUN_EVO_ENABLED"] = "1"

from longrun.core import evolution  # noqa: E402

check("A1 the controller resolves the fixture as its repo",
      os.path.realpath(evolution.repo_root()) == os.path.realpath(SHARED),
      (evolution.repo_root(), SHARED))
check("A2 it resolves the experiment's worktree as the fixture path",
      os.path.realpath(evolution._worktree_path(NAME)) == os.path.realpath(WT),
      (evolution._worktree_path(NAME), WT))

# ---- dirty the INTEGRATION checkout ------------------------------------------
with open(os.path.join(SHARED, "a.txt"), "w", encoding="utf-8") as f:
    f.write("DIRTY-UNCOMMITTED\n")
head_before = (git("rev-parse", "HEAD", cwd=SHARED).stdout or "").strip()

try:
    out = evolution.merge(NAME)
except Exception as e:  # noqa: BLE001 — a crash here is a FAIL, not an abort
    out = {"ok": False, "crashed": repr(e)}

check("B1 a dirty checkout makes merge() FAIL rather than merge",
      out.get("ok") is False, out)
check("B2 the result carries `dirty` with the offending path",
      (out.get("dirty") or []) == ["a.txt"], out.get("dirty"))
check("B3 the message says DIRTY and names the path",
      "DIRTY" in str(out.get("error") or "")
      and "a.txt" in str(out.get("error") or ""), out.get("error"))
check("B4 the message is NOT a conflict message (the defect being fixed)",
      "conflict" not in str(out.get("error") or "").lower(), out.get("error"))

# ---- the assertions that make the fix real -----------------------------------
head_after = (git("rev-parse", "HEAD", cwd=SHARED).stdout or "").strip()
check("B5 HEAD did not move (no merge commit was written)",
      head_before == head_after, (head_before, head_after))
check("B6 no restore point was torn for a merge that never ran",
      "restore" not in out, out.get("restore"))
check("B7 the branch was NOT integrated (its file is still absent)",
      not os.path.exists(os.path.join(SHARED, "b.txt")))
check("B8 the uncommitted work is untouched (nothing was discarded)",
      open(os.path.join(SHARED, "a.txt"), encoding="utf-8").read() == "DIRTY-UNCOMMITTED\n")

# ---- with the tree CLEAN the very same call must integrate the branch --------
git("checkout", "--", "a.txt", cwd=SHARED)
check("C0 the checkout is clean again",
      not (git("status", "--porcelain", "--untracked-files=no", cwd=SHARED).stdout or "").strip())

ok = evolution.merge(NAME)
check("C1 on a CLEAN checkout merge() integrates the experiment",
      ok.get("ok") is True, ok)
check("C2 the branch's file is now present on the integration checkout",
      os.path.exists(os.path.join(SHARED, "b.txt")))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
