#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (`git conflicts` reports a paused merge with its files and a summary.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""173079464b09 — `git conflicts` reports a paused merge with its files and a summary.

WHY: a merge/rebase/cherry-pick left PAUSED was only discovered when a later write
failed, and the operator saw it in GitLens ("Conflicts Detected") rather than in
Longrun. `repogit.history_state` now answers the whole paused state — `in_progress`,
`op`, the `unmerged` files, `count` and a one-line `summary` — and the SAME read backs
the `git.conflicts` tool, the Source panel's alert and the harness turn-start notice.

Contract:
  A  a clean checkout answers `in_progress: false`, no files, a plain summary;
  B  a paused merge answers `op: "merge"`, the unmerged file(s) and a summary naming it;
  C  the `git.conflicts` tool returns the SAME read (one implementation);
  D  the registry advertises `conflicts` as a READ;
  E  aborting the merge clears the state.

Run: python3 tests/acceptance/173079464b09_git_conflicts_reports_a_paused_merge_with_its_unmerged_files_and_a_summary.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as RG  # noqa: E402
from longrun.tools import registry as REG  # noqa: E402
from longrun.tools import tools as T  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def git(root, *a):
    return subprocess.run(["git", "-C", root] + list(a), capture_output=True, text=True)


_TMP = tempfile.mkdtemp(prefix="sf-conflicts-")
try:
    repo = os.path.join(_TMP, "r")
    os.makedirs(repo, exist_ok=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    with open(os.path.join(repo, "f.txt"), "w") as f:
        f.write("base\n")
    git(repo, "add", "f.txt")
    git(repo, "commit", "-qm", "base")

    # A — clean checkout: nothing in progress, honest summary
    a = RG.history_state(repo)
    check("A1 clean: in_progress is False", a.get("in_progress") is False, a)
    check("A2 clean: no op, no files, count 0",
          a.get("op") == "" and a.get("unmerged") == [] and a.get("count") == 0, a)
    check("A3 clean: summary says no conflict", a.get("summary") == "no conflict in progress", a)

    # A paused MERGE: two branches edit the same line and never reconcile.
    git(repo, "checkout", "-q", "-b", "side")
    with open(os.path.join(repo, "f.txt"), "w") as f:
        f.write("side\n")
    git(repo, "commit", "-qam", "side edit")
    git(repo, "checkout", "-q", "main")
    with open(os.path.join(repo, "f.txt"), "w") as f:
        f.write("main\n")
    git(repo, "commit", "-qam", "main edit")
    git(repo, "merge", "--no-ff", "-m", "merge side", "side")   # exits 1 on conflict

    b = RG.history_state(repo)
    check("B1 paused merge: in_progress is True", b.get("in_progress") is True, b)
    check("B2 paused merge: op names the operation", b.get("op") == "merge", b)
    check("B3 paused merge: the unmerged file is listed", "f.txt" in (b.get("unmerged") or []), b)
    check("B4 paused merge: count matches the list",
          b.get("count") == len(b.get("unmerged") or []) and b.get("count") >= 1, b)
    check("B5 paused merge: summary names the op and the file",
          "merge" in (b.get("summary") or "") and "f.txt" in (b.get("summary") or ""), b)
    check("B6 the summary is ONE line", "\n" not in (b.get("summary") or ""), b)
    check("B7 branch and head are reported",
          b.get("branch") == "main" and len(b.get("head") or "") >= 7, b)

    # C — the tool is the SAME read (no second implementation, no fence surprise)
    c = T._git_structured("conflicts", {"repo": repo, "workspace": repo}, "t-conflicts")
    check("C1 git.conflicts returns the paused state", c.get("in_progress") is True, c)
    check("C2 git.conflicts names the same files and summary",
          c.get("unmerged") == b.get("unmerged") and c.get("summary") == b.get("summary"), c)

    # D — advertised as a READ by the registry
    enum = REG.TOOL_SCHEMAS["git"]["properties"]["action"]["enum"] if hasattr(REG, "TOOL_SCHEMAS") else []
    check("D1 the registry advertises `conflicts`", "conflicts" in enum, enum)
    check("D2 `conflicts` is a read effect",
          REG.TOOL_EFFECTS.get("git.conflicts", {}).get("effect") == "read",
          REG.TOOL_EFFECTS.get("git.conflicts"))

    # E — abort clears the state
    git(repo, "merge", "--abort")
    e = RG.history_state(repo)
    check("E1 abort clears in_progress", e.get("in_progress") is False, e)
    check("E2 abort clears the file list", e.get("unmerged") == [], e)

    # F/G — the two CONSUMERS exist and use the same read (a static pin: the live
    # panel render was proven with a real paused merge in the Source panel).
    agent_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
                     encoding="utf-8").read()
    check("F1 the harness opens a turn with the paused-operation notice",
          "_rg.history_state(_ctop)" in agent_src
          and "A git operation is PAUSED here" in agent_src, "")
    check("F2 the notice is deduped per state and reset when resolved",
          'sess.get("git_conflict_seen")' in agent_src
          and 'sess.pop("git_conflict_seen", None)' in agent_src, "")
    js = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"),
              encoding="utf-8").read()
    check("G1 the Source panel reads /api/git/history with the status",
          "/api/git/history?" in js, "")
    check("G2 the panel draws the paused state as an ALERT",
          'class="git-conflict" role="alert"' in js
          and "data-git-conflict-abort" in js, "")
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

ok = sum(RESULTS)
print("\n%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
