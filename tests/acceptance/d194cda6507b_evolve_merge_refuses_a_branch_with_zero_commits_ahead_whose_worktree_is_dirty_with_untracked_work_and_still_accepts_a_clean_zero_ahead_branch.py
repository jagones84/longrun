#!/usr/bin/env python3
"""d194cda6507b — merge() refuses a 0-commit-ahead branch whose worktree is DIRTY.

Measured defect (2026-12-31, autodebug 20261231-2330): branch
`evo/ctx-files-missing-itemized` was 0 ahead / 0 behind Experimental-Refactor
(`rev-list --left-right --count` → `0 0`) while its worktree held the round's
ONLY deliverable as an UNTRACKED file (`?? tests/acceptance/8029d61c3854_…py`,
126 lines, a RED pin). `evolve.merge` printed "integrated … restore point" and
returned ok=true: a merge of NOTHING. The branch then read as merged, no unmerged
branch existed, the shared checkout was clean, and the only copy of the work sat
in a worktree one prune away from being deleted.

The fix: a branch with NOTHING to integrate (0 commits ahead) whose worktree is
not clean is REFUSED, naming the untracked/modified paths, so a merge that lands
nothing can never read as delivered. A CLEAN 0-ahead branch keeps its old
behaviour (ok, "already up to date"), and a real branch merges as before.

Deterministic and offline: throwaway `git init` repo + linked worktree under a
temp dir, driven through evolution's own env seams (`LONGRUN_EVO_REPO` /
`_ROOT` / `_MERGE` / `_BASE` / `_ENABLED`). Never the shared checkout.
"""
import os
import shutil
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


TMP = tempfile.mkdtemp(prefix="evo-0ahead-dirty-")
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

# --- the experiment of the INCIDENT: branch AT the trunk tip (0 commits ahead) --
NAME = "nothingahead"
WT = os.path.join(EVO_ROOT, "evo-" + NAME)
r = git("worktree", "add", "-b", "evo/" + NAME, WT, cwd=SHARED)
check("A0 an experiment worktree exists at evo-<name>", r.returncode == 0, r.stderr[:200])
ahead = (git("rev-list", "--count", "trunk..evo/%s" % NAME, cwd=SHARED).stdout or "").strip()
check("A1 the branch carries ZERO commits ahead of the target", ahead == "0", ahead)

# the round's only deliverable: an UNTRACKED file inside the worktree
DELIVERABLE = os.path.join("tests", "untracked_deliverable.py")
os.makedirs(os.path.join(WT, "tests"), exist_ok=True)
with open(os.path.join(WT, DELIVERABLE), "w", encoding="utf-8") as f:
    f.write("print('the round's only deliverable')\n")
st_wt = (git("status", "--porcelain", "--untracked-files=all", cwd=WT).stdout or "")
check("A2 the worktree shows it as an untracked path",
      "?? tests/untracked_deliverable.py" in st_wt, st_wt)

# --- a second experiment that is a LEGITIMATE non-empty branch -----------------
NAME2 = "realwork"
WT2 = os.path.join(EVO_ROOT, "evo-" + NAME2)
r2 = git("worktree", "add", "-b", "evo/" + NAME2, WT2, cwd=SHARED)
check("A3 a second experiment worktree exists", r2.returncode == 0, r2.stderr[:200])
with open(os.path.join(WT2, "b.txt"), "w", encoding="utf-8") as f:
    f.write("two\n")
git("add", "b.txt", cwd=WT2)
git("commit", "-m", "evo(%s): add b" % NAME2, cwd=WT2)

os.environ["LONGRUN_EVO_REPO"] = SHARED
os.environ["LONGRUN_EVO_ROOT"] = EVO_ROOT
os.environ["LONGRUN_EVO_MERGE"] = "trunk"
os.environ["LONGRUN_EVO_BASE"] = "trunk"
os.environ["LONGRUN_EVO_ENABLED"] = "1"

from longrun.core import evolution  # noqa: E402

check("A4 the controller resolves the fixture as its repo",
      os.path.realpath(evolution.repo_root()) == os.path.realpath(SHARED),
      (evolution.repo_root(), SHARED))

head_before = (git("rev-parse", "HEAD", cwd=SHARED).stdout or "").strip()
tags_before = (git("tag", cwd=SHARED).stdout or "").split()

# ---- B: 0 ahead + DIRTY worktree (untracked deliverable) → REFUSE ------------
try:
    out = evolution.merge(NAME)
except Exception as e:  # noqa: BLE001 — a crash here is a FAIL, not an abort
    out = {"ok": False, "crashed": repr(e)}

err = str(out.get("error") or "")
check("B1 a 0-ahead branch with a dirty worktree makes merge() FAIL (not ok)",
      out.get("ok") is False, out)
check("B2 the refusal names the UNTRACKED path that would be lost",
      "tests/untracked_deliverable.py" in err, err)
check("B3 the refusal carries the dirty paths in a structured field",
      "tests/untracked_deliverable.py" in (out.get("worktree_dirty") or []),
      out.get("worktree_dirty"))
check("B3b the refusal names the worktree the work lives in",
      os.path.realpath(str(out.get("worktree") or "")) == os.path.realpath(WT),
      (out.get("worktree"), WT))
check("B4 the refusal says the branch has NOTHING to integrate",
      "0 commits" in err or "nothing to integrate" in err, err)
check("B5 the refusal is NOT a conflict message",
      "conflict" not in err.lower(), err)

head_after = (git("rev-parse", "HEAD", cwd=SHARED).stdout or "").strip()
check("B6 HEAD did not move (no merge commit was written)",
      head_before == head_after, (head_before, head_after))
check("B7 no restore point was torn for a merge that never ran",
      "restore" not in out, out.get("restore"))
check("B8 no tag was created on the fixture",
      (git("tag", cwd=SHARED).stdout or "").split() == tags_before)
check("B9 the untracked deliverable is untouched (nothing discarded)",
      os.path.exists(os.path.join(WT, DELIVERABLE)))

# ---- C: the same 0-ahead branch, worktree made CLEAN → old behaviour ---------
os.remove(os.path.join(WT, DELIVERABLE))
check("C0 the experiment worktree is clean again",
      not (git("status", "--porcelain", "--untracked-files=all", cwd=WT).stdout or "").strip())
clean = evolution.merge(NAME)
check("C1 a CLEAN 0-ahead branch keeps the OLD behaviour: ok=True (a truthful no-op)",
      clean.get("ok") is True, clean)
check("C1b the clean no-op carries no worktree_dirty refusal field",
      not clean.get("worktree_dirty") and not clean.get("nothing_to_integrate"), clean)

# ---- D: 0 ahead + MODIFIED tracked file → REFUSE -----------------------------
with open(os.path.join(WT, "a.txt"), "w", encoding="utf-8") as f:
    f.write("EDITED-IN-WORKTREE\n")
try:
    out2 = evolution.merge(NAME)
except Exception as e:  # noqa: BLE001
    out2 = {"ok": False, "crashed": repr(e)}
err2 = str(out2.get("error") or "")
check("D1 a 0-ahead branch whose worktree has a MODIFIED tracked file is refused too",
      out2.get("ok") is False and "a.txt" in err2, out2)
git("checkout", "--", "a.txt", cwd=WT)

# ---- E: a legitimate non-empty branch still merges (normal flow intact) ------
ok = evolution.merge(NAME2)
check("E1 a branch with real commits still merges", ok.get("ok") is True, ok)
check("E2 its file arrived on the integration checkout",
      os.path.exists(os.path.join(SHARED, "b.txt")))

shutil.rmtree(TMP, ignore_errors=True)
print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
