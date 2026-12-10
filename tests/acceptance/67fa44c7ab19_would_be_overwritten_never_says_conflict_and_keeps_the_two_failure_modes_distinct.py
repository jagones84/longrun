#!/usr/bin/env python3
"""67fa44c7ab19 — `would be overwritten` NEVER says `conflict`, and the modes stay distinct.

THE defect of subjob J168.1, pinned. `merge()` used to decide the failure with ONE
boolean:

    conflict = ("CONFLICT" in out+err or "would be overwritten" in out+err)

so a dirty integration checkout — where nothing clashes and the index has nothing
unmerged — was reported as `merge conflict integrating '<name>' — aborted, tree
unchanged`. Agents then hunted a content conflict that did not exist, and `merge
--abort` was invoked against a merge that had never started.

The fix extracts the classifier into the pure `classify_merge_failure` and gives each
mode its own branch: `conflict` keeps `merge --abort` and names files; `overwrite`
returns `overwrites` and must not contain the word `conflict` ANYWHERE in its payload.
That last assertion is the one a future refactor is most likely to break.

Deterministic and offline: no repo is even needed — the classifier is pure, and the
real-overwrite case is driven through `merge()` on a throwaway fixture.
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


from longrun.core import evolution  # noqa: E402

# ---- A: the pure classifier, both directions --------------------------------
REAL_OVERWRITE = ("error: Your local changes to the following files would be "
                  "overwritten by merge:\n\tsrc/a.py\n\tsrc/b.py\n"
                  "Please commit your changes or stash them before you merge.\n"
                  "Aborting")

kind, files = evolution.classify_merge_failure("", REAL_OVERWRITE)
check("A1 an overwrite output classifies as `overwrite`, NOT `conflict`",
      kind == "overwrite", kind)
check("A2 its files are the INDENTED paths git listed",
      files == ["src/a.py", "src/b.py"], files)
check("A3 the classifier's own output never says conflict",
      "conflict" not in (kind + " ".join(files)).lower(), (kind, files))

# A CONFLICT must still classify as a conflict — the fix must not invert them.
kind2, files2 = evolution.classify_merge_failure(
    "", "CONFLICT (content): Merge conflict in src/a.py")
check("A4 a CONFLICT output still classifies as `conflict`", kind2 == "conflict", kind2)
check("A5 the two modes are DISTINCT", kind != kind2, (kind, kind2))

# ---- B: through merge() on a fixture whose trunk is dirty -------------------
TMP = tempfile.mkdtemp(prefix="evo-overwrite-")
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
git("commit", "-m", "base", cwd=SHARED)

NAME = "overwrite"
WT = os.path.join(EVO_ROOT, "evo-" + NAME)
r = git("worktree", "add", "-b", "evo/" + NAME, WT, cwd=SHARED)
check("B0 an experiment worktree exists", r.returncode == 0, r.stderr[:200])
with open(os.path.join(WT, "c.txt"), "w", encoding="utf-8") as f:
    f.write("three\n")
git("add", "c.txt", cwd=WT)
git("commit", "-m", "evo(%s): add c" % NAME, cwd=WT)

os.environ["LONGRUN_EVO_REPO"] = SHARED
os.environ["LONGRUN_EVO_ROOT"] = EVO_ROOT
os.environ["LONGRUN_EVO_MERGE"] = "trunk"
os.environ["LONGRUN_EVO_BASE"] = "trunk"
os.environ["LONGRUN_EVO_ENABLED"] = "1"

# Dirty the trunk. With the precheck in place this is the DIRTY branch; the classifier
# is what guarantees the WORDING, so the same words are asserted here too.
with open(os.path.join(SHARED, "a.txt"), "w", encoding="utf-8") as f:
    f.write("DIRTY\n")

out = evolution.merge(NAME)
payload = repr(out).lower()
check("B1 the merge is refused", out.get("ok") is False, out)
check("B2 the payload NEVER contains the word `conflict`",
      "conflict" not in payload, out)
check("B3 the error names the dirty/overwrite situation instead",
      ("dirty" in payload) or ("overwrit" in payload), out.get("error"))
check("B4 the payload carries the offending path in `dirty` or `overwrites`",
      (out.get("dirty") or out.get("overwrites") or []) == ["a.txt"],
      (out.get("dirty"), out.get("overwrites")))
check("B5 no unmerged index was left behind (this was never a conflict)",
      evolution._unmerged() == [], evolution._unmerged())

# ---- C: the classifier's file extraction is not a no-op ---------------------
check("C1 an overwrite with NO indented paths yields an empty (not wrong) list",
      evolution.classify_merge_failure(
          "", "error: Your local changes would be overwritten by merge")[1] == [],
      evolution.classify_merge_failure(
          "", "error: Your local changes would be overwritten by merge"))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
