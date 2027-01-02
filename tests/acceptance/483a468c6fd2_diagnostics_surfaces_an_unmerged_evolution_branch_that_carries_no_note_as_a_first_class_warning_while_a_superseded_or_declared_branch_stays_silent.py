#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (diagnostics surfaces an UNMERGED evolution branch that carries) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""483a468c6fd2 — diagnostics surfaces an UNMERGED evolution branch that carries
no note as a first-class warning, while a SUPERSEDED or DECLARED branch stays
silent.

WHY (2026-12-26, operator: "fixare longrun per sempre come codebase
auto-evolutiva"): an evo branch/worktree is CLOSED only when MERGED (or
explicitly abandoned, with its state on the record). Measured the same day: 18
orphaned worktrees accumulated while nobody was watching, because NOTHING turned
that silence into a signal — so the codebase depended on a human noticing. This
check IS the signal: `diagnostics.worktree_issues()` reads
`repogit.unmerged_branches` (ancestry vs the checkout's OWN branch) and raises a
WARNING for a branch that still carries unmerged LINES (`missing > 0`) and has NO
`refs/notes/longrun` note. `service.stale` already rides as a first-class issue
beside it, so both halves of the self-watch are first-class.

Contract:
  A  an unmerged branch with real work and NO note -> ONE `evo.unmerged_branch`
     warning (panel=diagnostics), naming the branch and its unmerged line count
  B  a SUPERSEDED branch (a rebase/cherry-pick landed every line, `missing == 0`)
     is SILENT
  C  a DECLARED branch (its tip carries a `refs/notes/longrun` note) is SILENT
  D  `worktree_issues` is registered in `diagnostics.collect` and `service.stale`
     is a first-class issue beside it

Deterministic: a throwaway git repo in a temp dir; no model, no network, no server.
Run: python3 tests/acceptance/483a468c6fd2_*.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.core import diagnostics as D   # noqa: E402
from longrun.core import repogit as RG      # noqa: E402

SRC = open(os.path.join(REPO, "src", "longrun", "core", "diagnostics.py"),
           encoding="utf-8").read()


def _git(repo, *args):
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    return subprocess.run(["git", "-C", repo, *args], capture_output=True,
                          text=True, env=env)


_TMP = tempfile.mkdtemp(prefix="lr-483a-")
_git(_TMP, "init", "-q")
_git(_TMP, "checkout", "-q", "-b", "main")
open(os.path.join(_TMP, "a.txt"), "w").write("base\n")
_git(_TMP, "add", "-A")
_git(_TMP, "commit", "-q", "-m", "base")
# a branch with REAL unmerged work and NO note
_git(_TMP, "checkout", "-q", "-b", "evo/orphan")
open(os.path.join(_TMP, "b.txt"), "w").write("orphan work\n")
_git(_TMP, "add", "-A")
_git(_TMP, "commit", "-q", "-m", "orphan")
_git(_TMP, "checkout", "-q", "main")

# ---- A) an unmerged branch with work and no note -> one warning ---------------
_A = D.worktree_issues(_TMP)
_codes = [i.get("code") for i in _A]
check("A1 exactly one evo.unmerged_branch warning",
      _codes == ["evo.unmerged_branch"], _A)
check("A2 it is a WARNING on the diagnostics panel, naming the branch",
      bool(_A) and _A[0].get("severity") == "warning"
      and "evo/orphan" in (_A[0].get("title") or "")
      and _A[0].get("panel") == "diagnostics", _A[0] if _A else None)
check("A3 the body tells the operator to merge it or leave a note",
      bool(_A) and "note" in (_A[0].get("message") or "").lower()
      and "merge" in (_A[0].get("message") or "").lower())

# ---- B) a superseded branch (no missing lines) is silent ----------------------
_git(_TMP, "checkout", "-q", "-b", "evo/superseded")
_git(_TMP, "commit", "-q", "--allow-empty", "-m", "empty")
_git(_TMP, "checkout", "-q", "main")
_B = D.worktree_issues(_TMP)
check("B1 a superseded branch (missing==0) never names evo/superseded",
      all("evo/superseded" not in (i.get("title") or "") for i in _B), _B)
check("B2 the real orphan is still the only finding",
      [i.get("code") for i in _B] == ["evo.unmerged_branch"], _B)

# ---- C) a DECLARED branch (a note on its tip) is silent -----------------------
_res = RG.note_add(_TMP, "evo/orphan", "kept intentionally: waiting on upstream")
_C = D.worktree_issues(_TMP)
check("C1 a branch carrying its own note is DECLARED -> silent",
      all(i.get("code") != "evo.unmerged_branch" for i in _C), _C)

# ---- D) wiring: registered + service.stale is first-class beside it -----------
check("D1 worktree_issues is registered in collect()",
      '("worktrees", worktree_issues)' in SRC)
check("D2 the issue code is declared once in the source",
      SRC.count('"evo.unmerged_branch"') == 1)
check("D3 service.stale is already a first-class issue (the other half)",
      '"service.stale", "warning"' in SRC)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
