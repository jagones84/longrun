#!/usr/bin/env python3
"""f60f7e6172a1 — a REAL content conflict still reports `conflict` PLUS the file list.

The dirty precheck must not swallow the genuine case. When two branches change the same
hunk, `git merge --no-ff` leaves the index unmerged and the caller must be told (a) that
it was a conflict, (b) WHICH files clash, and (c) how to recover on the branch — the
hint that names the target-into-branch merge and the rebase exception.

Measured contract: `classify_merge_failure` is the ONE place the two failure modes are
told apart, and `merge()` refines the file list from `_unmerged()` (the index), not from
the message text, because git's message names the file in one of several spellings.

Deterministic and offline: throwaway repos under a temp dir, no network, no model.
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


# ---- A: the pure classifier, in isolation -----------------------------------
from longrun.core import evolution  # noqa: E402

kind, files = evolution.classify_merge_failure(
    "Auto-merging src/a.py",
    "CONFLICT (content): Merge conflict in src/a.py\n"
    "Automatic merge failed; fix conflicts and then commit the result.")
check("A1 a CONFLICT output classifies as `conflict`", kind == "conflict", kind)
check("A2 the clashing file is extracted from git's own message",
      files == ["src/a.py"], files)

# ---- B: a REAL conflict through merge() itself ------------------------------
TMP = tempfile.mkdtemp(prefix="evo-conflict-")
SHARED = os.path.join(TMP, "shared")
EVO_ROOT = os.path.join(TMP, "evo")
os.makedirs(SHARED)
os.makedirs(EVO_ROOT)
for a in (("init",), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
          ("checkout", "-b", "trunk")):
    git(*a, cwd=SHARED)

TARGET = os.path.join(SHARED, "a.txt")
with open(TARGET, "w", encoding="utf-8") as f:
    f.write("line1\nline2\nline3\n")
git("add", "a.txt", cwd=SHARED)
git("commit", "-m", "base", cwd=SHARED)

NAME = "clash"
WT = os.path.join(EVO_ROOT, "evo-" + NAME)
r = git("worktree", "add", "-b", "evo/" + NAME, WT, cwd=SHARED)
check("B0 an experiment worktree exists", r.returncode == 0, r.stderr[:200])

# The branch changes the SAME line the trunk is about to change.
with open(os.path.join(WT, "a.txt"), "w", encoding="utf-8") as f:
    f.write("line1\nBRANCH-SIDE\nline3\n")
git("add", "a.txt", cwd=WT)
git("commit", "-m", "evo(%s): branch edit" % NAME, cwd=WT)

# The trunk moves the same hunk the other way.
with open(TARGET, "w", encoding="utf-8") as f:
    f.write("line1\nTRUNK-SIDE\nline3\n")
git("commit", "-am", "trunk edit", cwd=SHARED)

os.environ["LONGRUN_EVO_REPO"] = SHARED
os.environ["LONGRUN_EVO_ROOT"] = EVO_ROOT
os.environ["LONGRUN_EVO_MERGE"] = "trunk"
os.environ["LONGRUN_EVO_BASE"] = "trunk"
os.environ["LONGRUN_EVO_ENABLED"] = "1"

out = evolution.merge(NAME)
check("B1 a real clash makes merge() FAIL", out.get("ok") is False, out)
check("B2 the error says the word `conflict`",
      "conflict" in str(out.get("error") or "").lower(), out.get("error"))
check("B3 the clashing file is NAMED in `conflicts`",
      (out.get("conflicts") or []) == ["a.txt"], out.get("conflicts"))
check("B4 the hint names the target-into-branch recovery",
      "merge" in str(out.get("hint") or "").lower(), out.get("hint"))
check("B5 the merge was aborted (no merge in progress left behind)",
      evolution._in_progress() in ("", None), evolution._in_progress())
check("B6 the tree is unchanged (the trunk kept its own side)",
      open(TARGET, encoding="utf-8").read() == "line1\nTRUNK-SIDE\nline3\n",
      open(TARGET, encoding="utf-8").read())

# ---- C: the classifier never confuses the two modes -------------------------
k2, f2 = evolution.classify_merge_failure(
    "", "fatal: something unrelated")
check("C1 an unrecognised failure is neither conflict nor overwrite",
      k2 == "error" and f2 == [], (k2, f2))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
