#!/usr/bin/env python3
"""4c5780cd8c6a — scratch deliveries NEVER appear as git-status untracked.

WHY (operator correction 2026-12-28, class fix of 87b4a362 + c3c3e44f):
deliveries belong in `<workspace>/.longrun/scratch/` (gitignored, and
`.gitignore` itself is correct). `repogit.status()` must mirror git's view
exactly: untracked = ONLY non-ignored untracked files. Enumerating ignored
scratch files into untracked rows made the Source panel show 534 gitignored
scratch files as "changes" on a clean trunk (`git status --porcelain` = 0).

Delivery proof ("did I write a file this turn") is a SEPARATE surface (the
turn write-record / read-back), NEVER git status.

This pin locks: a scratch delivery (top-level or nested) is NOT in
`repogit.status` untracked paths and NOT in counts; a repo-root untracked
file still appears (still flagged); other ignored files stay hidden.

Run: python3 tests/acceptance/4c5780cd8c6a_readback_scratch_delivery_counts_as_written_in_git_status.py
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


WS = tempfile.mkdtemp(prefix="readback-scratch-")
subprocess.run(["git", "init", "-q"], cwd=WS, check=True)
with open(os.path.join(WS, ".gitignore"), "w", encoding="utf-8") as f:
    f.write(".longrun/\nignored-dir/\n")
os.makedirs(os.path.join(WS, ".longrun", "scratch"))
os.makedirs(os.path.join(WS, ".longrun", "scratch", "bulk"))
os.makedirs(os.path.join(WS, "ignored-dir"))
with open(os.path.join(WS, ".longrun", "scratch", "delivery.md"), "w",
          encoding="utf-8") as f:
    f.write("# scratch delivery\n")
with open(os.path.join(WS, ".longrun", "scratch", "bulk", "copy.md"), "w",
          encoding="utf-8") as f:
    f.write("# nested bulk copy — must stay hidden\n")
with open(os.path.join(WS, "ignored-dir", "hidden.md"), "w",
          encoding="utf-8") as f:
    f.write("# ignored, not scratch\n")
with open(os.path.join(WS, "DELIVERY.md"), "w", encoding="utf-8") as f:
    f.write("# repo-root delivery\n")

from longrun.core import repogit  # noqa: E402

st = repogit.status(WS)
check("status ok", st.get("ok") is True, st.get("error"))
paths = [r.get("path") for r in st.get("untracked") or []]
check("A1 scratch delivery NOT in untracked paths",
      ".longrun/scratch/delivery.md" not in paths
      and not any(p.startswith(".longrun/scratch/") for p in paths), paths)
check("A2 repo-root untracked delivery still flagged",
      "DELIVERY.md" in paths, paths)
check("A3 other ignored files stay hidden",
      not any("ignored-dir" in p for p in paths), paths)
check("A4 counts.untracked excludes scratch",
      st.get("counts", {}).get("untracked") == len(paths)
      and ".longrun/scratch/delivery.md" not in paths,
      st.get("counts"))
check("A5 nested scratch bulk files stay hidden",
      ".longrun/scratch/bulk/copy.md" not in paths
      and not any(p.startswith(".longrun/scratch/bulk/") for p in paths),
      paths)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
