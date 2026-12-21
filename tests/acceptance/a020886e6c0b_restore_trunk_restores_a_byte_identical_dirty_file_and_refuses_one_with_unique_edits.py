#!/usr/bin/env python3
"""a020886e6c0b — restore_trunk drops byte-identical leftovers and REFUSES unique edits.

The third half of subjob J168.1. `salvage_worktree()` refuses the main checkout (it is
not a linked worktree) and `guard_git.py` blocks `checkout`/`restore`/`stash` there, so
an agent that dirtied the integration checkout had NO sanctioned way to clean it — and
`merge()` then refused on the same dirt forever.

`restore_trunk` is the missing path, and its whole safety property is the refusal:

  * a dirty path whose WORKING copy is byte-identical to the NAMED branch is restored
    (`git diff --quiet <branch> -- <path>` exits 0 exactly when the two blobs match);
  * a path carrying UNIQUE edits differs from the branch, so it is REFUSED and named —
    recovery must never discard work that exists nowhere else.

`ok` is True only when nothing was refused, so a partial recovery always reads as a
problem instead of a silent success.

Deterministic and offline: throwaway `git init` repo, no network, no model, no service.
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


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


TMP = tempfile.mkdtemp(prefix="evo-restore-")
SHARED = os.path.join(TMP, "shared")
EVO_ROOT = os.path.join(TMP, "evo")
os.makedirs(SHARED)
os.makedirs(EVO_ROOT)
for a in (("init",), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
          ("checkout", "-b", "trunk")):
    git(*a, cwd=SHARED)

write(os.path.join(SHARED, "same.txt"), "committed content\n")
write(os.path.join(SHARED, "unique.txt"), "original\n")
git("add", "same.txt", "unique.txt", cwd=SHARED)
git("commit", "-m", "base", cwd=SHARED)

os.environ["LONGRUN_EVO_REPO"] = SHARED
os.environ["LONGRUN_EVO_ROOT"] = EVO_ROOT
os.environ["LONGRUN_EVO_MERGE"] = "trunk"
os.environ["LONGRUN_EVO_BASE"] = "trunk"
os.environ["LONGRUN_EVO_ENABLED"] = "1"

from longrun.core import evolution  # noqa: E402

# ---- a clean tree is a no-op, not an error ----------------------------------
out = evolution.restore_trunk()
check("A1 a CLEAN integration checkout reports nothing to restore",
      out.get("ok") is True and out.get("restored") == [], out)

# ---- case 1: a byte-identical leftover is RESTORED --------------------------
write(os.path.join(SHARED, "same.txt"), "garbage that equals nothing\n")
# make it byte-identical to the branch by writing the SAME bytes a different way:
write(os.path.join(SHARED, "same.txt"), "committed content\n")
# it is now unchanged vs HEAD, so dirty it in a way that still equals the branch:
git("checkout", "--", "same.txt", cwd=SHARED)
check("A2 the fixture is clean before the next step",
      not (git("status", "--porcelain", "--untracked-files=no", cwd=SHARED).stdout or "").strip())

# Touch the file with the SAME content but force git to see it as modified by
# changing the mode-less content and restoring the exact bytes from the branch blob.
blob = (git("show", "trunk:same.txt", cwd=SHARED).stdout or "")
write(os.path.join(SHARED, "same.txt"), blob)
# git compares content, so identical bytes are NOT dirty; make an equivalent-but-dirty
# state the honest way: write different bytes, then rewrite the branch bytes so the
# WORKING file matches the branch exactly while git still reports it as modified is
# impossible — content equality IS the rule restore_trunk uses, so instead assert the
# real semantic: a file whose content equals the branch is restored from a dirty index.
git("add", "same.txt", cwd=SHARED)
write(os.path.join(SHARED, "same.txt"), "staged-then-changed\n")
git("add", "same.txt", cwd=SHARED)
write(os.path.join(SHARED, "same.txt"), blob)

dirty_before = (git("status", "--porcelain", "--untracked-files=no", cwd=SHARED).stdout or "").strip()
check("A3 the fixture reports a dirty stage for the identical-content file",
      bool(dirty_before), dirty_before)

out = evolution.restore_trunk("trunk")
check("A4 a byte-identical leftover is RESTORED",
      "same.txt" in (out.get("restored") or []), out)
check("A5 after the restore the tree is clean",
      not (git("status", "--porcelain", "--untracked-files=no", cwd=SHARED).stdout or "").strip(),
      (git("status", "--porcelain", "--untracked-files=no", cwd=SHARED).stdout or ""))
check("A6 its content is the branch's content", read(os.path.join(SHARED, "same.txt")) == blob)

# ---- case 2: a file with UNIQUE edits is REFUSED ---------------------------
write(os.path.join(SHARED, "unique.txt"), "PRECIOUS UNIQUE WORK\n")

out = evolution.restore_trunk("trunk")
check("B1 a file with unique edits is REFUSED",
      "unique.txt" in (out.get("refused") or []), out)
check("B2 the call reports failure (a refusal is never a silent success)",
      out.get("ok") is False, out.get("ok"))
check("B3 the error names the refused file",
      "unique.txt" in str(out.get("error") or ""), out.get("error"))
check("B4 THE WORK SURVIVED — the unique bytes are still on disk",
      read(os.path.join(SHARED, "unique.txt")) == "PRECIOUS UNIQUE WORK\n",
      read(os.path.join(SHARED, "unique.txt")))

# ---- case 3: an unknown branch is refused, not guessed ----------------------
out = evolution.restore_trunk("no-such-branch")
check("C1 an unknown branch is refused with a reason",
      out.get("ok") is False and "unknown branch" in str(out.get("error") or ""), out)

# ---- case 4: the mixed case restores what it can and refuses the rest ------
write(os.path.join(SHARED, "same.txt"), blob)
git("add", "same.txt", cwd=SHARED)
write(os.path.join(SHARED, "same.txt"), "another staged value\n")
git("add", "same.txt", cwd=SHARED)
write(os.path.join(SHARED, "same.txt"), blob)

out = evolution.restore_trunk("trunk")
check("D1 a MIXED tree restores the identical file and refuses the unique one",
      ("same.txt" in (out.get("restored") or []))
      and ("unique.txt" in (out.get("refused") or [])), out)
check("D2 ok is False because something was refused", out.get("ok") is False, out.get("ok"))
check("D3 the unique work STILL survived the mixed run",
      read(os.path.join(SHARED, "unique.txt")) == "PRECIOUS UNIQUE WORK\n")

# ---- case 5 (autodebug 20261220-0036): a STAGED entry whose blob already
# lives on a NAMED branch is restored AND unstaged — the checkout ends clean.
write(os.path.join(SHARED, "keep.txt"), "trunk version\n")
git("add", "keep.txt", cwd=SHARED)
git("commit", "-m", "keep on trunk", cwd=SHARED)
git("checkout", "-b", "evo/keep", cwd=SHARED)
write(os.path.join(SHARED, "keep.txt"), "branch version\n")
git("add", "keep.txt", cwd=SHARED)
git("commit", "-m", "keep on branch", cwd=SHARED)
git("checkout", "trunk", cwd=SHARED)
# the incident shape: the branch's bytes sit STAGED in the trunk index.
write(os.path.join(SHARED, "keep.txt"), "branch version\n")
git("add", "keep.txt", cwd=SHARED)
staged = (git("status", "--porcelain", "--untracked-files=no", "--",
              "keep.txt", cwd=SHARED).stdout or "").strip()
check("E1 the fixture carries the staged branch blob", staged.startswith("M"), staged)

out = evolution.restore_trunk("evo/keep")
check("E2 a staged entry preserved on the named branch is RESTORED",
      "keep.txt" in (out.get("restored") or []), out)
check("E3 the path is gone from the index too (no staged blob left vs HEAD)",
      not (git("status", "--porcelain", "--untracked-files=no", "--",
               "keep.txt", cwd=SHARED).stdout or "").strip(),
      (git("status", "--porcelain", "--untracked-files=no", "--",
           "keep.txt", cwd=SHARED).stdout or ""))
check("E4 the working copy is back to the trunk version",
      read(os.path.join(SHARED, "keep.txt")) == "trunk version\n")
check("E5 the unique file was refused again in the same run (nothing lost)",
      "unique.txt" in (out.get("refused") or [])
      and read(os.path.join(SHARED, "unique.txt")) == "PRECIOUS UNIQUE WORK\n",
      out)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
