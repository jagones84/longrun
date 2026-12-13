#!/usr/bin/env python3
"""6455ab7759f6 — merge() gates: dry-run conflict, silent-loss suspect, clean add.

Two gates run BEFORE any merge is attempted:
(1) `merge-tree` dry-run predicts conflicts and names the files, tree untouched;
(2) a clean-merge loss suspect (delete-vs-modify, both sides removing the same
original line, or both sides ADDING the same definition) is refused until the
tip commit body carries `ACK-DELETE: <path>`.
A clean addition merges and reports the preview tree.

Deterministic and offline: throwaway repos under a temp dir, no network.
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
          + ((" :: " + str(detail)[:600]) if detail and not ok else ""))


def git(*argv, cwd=None):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


def make_repo(tag):
    tmp = tempfile.mkdtemp(prefix="evo-gate-%s-" % tag)
    shared, evo_root = os.path.join(tmp, "shared"), os.path.join(tmp, "evo")
    os.makedirs(shared)
    os.makedirs(evo_root)
    for a in (("init",), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
              ("checkout", "-b", "trunk")):
        git(*a, cwd=shared)
    return shared, evo_root


def env(shared, evo_root):
    os.environ["LONGRUN_EVO_REPO"] = shared
    os.environ["LONGRUN_EVO_ROOT"] = evo_root
    os.environ["LONGRUN_EVO_MERGE"] = "trunk"
    os.environ["LONGRUN_EVO_BASE"] = "trunk"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"


def worktree(shared, evo_root, name):
    wt = os.path.join(evo_root, "evo-" + name)
    git("worktree", "add", "-b", "evo/" + name, wt, cwd=shared)
    return wt


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


BASE = "header one\nline two\nline three\nline four\nline five\nline six\ntail end\n"

# ---- A: dry-run predicts the conflict, names it, touches nothing ------------
from longrun.core import evolution  # noqa: E402

shared, evo_root = make_repo("a")
write(os.path.join(shared, "a.txt"), BASE)
git("add", "a.txt", cwd=shared)
git("commit", "-m", "base", cwd=shared)
wt = worktree(shared, evo_root, "clash")
write(os.path.join(wt, "a.txt"), BASE.replace("line two", "BRANCH"))
git("commit", "-am", "evo(clash): branch edit", cwd=wt)
write(os.path.join(shared, "a.txt"), BASE.replace("line two", "TRUNK"))
git("commit", "-am", "trunk edit", cwd=shared)
env(shared, evo_root)
out = evolution.merge("clash")
check("A1 dry-run refusal is ok=False", out.get("ok") is False, out)
check("A2 error says conflict", "conflict" in str(out.get("error") or "").lower(), out.get("error"))
check("A3 conflicts names a.txt", (out.get("conflicts") or []) == ["a.txt"], out.get("conflicts"))
check("A4 tree untouched", open(os.path.join(shared, "a.txt"), encoding="utf-8").read()
      == BASE.replace("line two", "TRUNK"), open(os.path.join(shared, "a.txt"), encoding="utf-8").read())
check("A5 no restore point torn (no pre-merge tag)",
      not git("tag", "-l", "evo/pre-merge-clash", cwd=shared).stdout.strip())

# ---- B: CLEAN merge, both sides remove the same line: refused, then ACK
# Branch deletes "line six"; trunk deletes "line six" AND fixes "line two".
# git merges this clean (both wanted line six gone) — without the ledger the
# deletion is invisible. The gate refuses until the tip acks the path.
shared, evo_root = make_repo("b")
write(os.path.join(shared, "a.txt"), BASE)
git("add", "a.txt", cwd=shared)
git("commit", "-m", "base", cwd=shared)
wt = worktree(shared, evo_root, "rewrite")
write(os.path.join(wt, "a.txt"), BASE.replace("line six\n", ""))
git("commit", "-am", "evo(rewrite): drop line six", cwd=wt)
write(os.path.join(shared, "a.txt"),
      BASE.replace("line two", "line two FIXED").replace("line six\n", ""))
git("commit", "-am", "trunk fix", cwd=shared)
env(shared, evo_root)
out = evolution.merge("rewrite")
check("B1 loss suspect refuses the CLEAN merge", out.get("ok") is False
      and (out.get("loss_suspect") or []) == ["a.txt"], out)
check("B2 tree untouched after refusal",
      open(os.path.join(shared, "a.txt"), encoding="utf-8").read()
      == BASE.replace("line two", "line two FIXED").replace("line six\n", ""))
# ACK in a new evolve-style tip commit (empty change would noop via
# evolve{commit}; a raw commit keeps the tip recognisable for the test).
git("commit", "--allow-empty", "-m", "evo(rewrite): ACK-DELETE: a.txt (line six dropped both sides)", cwd=wt)
out = evolution.merge("rewrite")
check("B3 ACK-DELETE tip merges", out.get("ok") is True, out)
check("B4 merged tree has fix, no line six",
      open(os.path.join(shared, "a.txt"), encoding="utf-8").read()
      == BASE.replace("line two", "line two FIXED").replace("line six\n", ""))
check("B5 preview tree reported", bool(out.get("preview_tree")))
check("B6 deletion_ack reported", out.get("deletion_ack") == ["a.txt"], out.get("deletion_ack"))

# ---- C: clean addition merges on first try ----------------------------------
shared, evo_root = make_repo("c")
write(os.path.join(shared, "a.txt"), BASE)
git("add", "a.txt", cwd=shared)
git("commit", "-m", "base", cwd=shared)
wt = worktree(shared, evo_root, "add")
write(os.path.join(wt, "b.txt"), "brand new file\n")
git("add", "b.txt", cwd=wt)
git("commit", "-m", "evo(add): add file", cwd=wt)
env(shared, evo_root)
out = evolution.merge("add")
check("C1 clean addition merges", out.get("ok") is True, out)
check("C2 new file present on trunk",
      open(os.path.join(shared, "b.txt"), encoding="utf-8").read() == "brand new file\n")

# ---- D: both sides add the same definition: refused as duplicate suspect ----
shared, evo_root = make_repo("d")
write(os.path.join(shared, "m.py"), "x = 1\n")
git("add", "m.py", cwd=shared)
git("commit", "-m", "base", cwd=shared)
wt = worktree(shared, evo_root, "dup")
# Branch inserts the definition at the TOP, trunk appends it at the BOTTOM:
# the merge is clean and keeps BOTH copies of the same `def` (Python keeps
# the last — the silent duplicate of the dev.to measurement).
write(os.path.join(wt, "m.py"), "def test_same():\n    return 'branch'\n\nx = 1\n")
git("commit", "-am", "evo(dup): add test", cwd=wt)
write(os.path.join(shared, "m.py"), "x = 1\n\ndef test_same():\n    return 'trunk'\n")
git("commit", "-am", "trunk add test", cwd=shared)
env(shared, evo_root)
out = evolution.merge("dup")
check("D1 duplicate definition refused as loss suspect", out.get("ok") is False
      and (out.get("loss_suspect") or []) == ["m.py"], out)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
