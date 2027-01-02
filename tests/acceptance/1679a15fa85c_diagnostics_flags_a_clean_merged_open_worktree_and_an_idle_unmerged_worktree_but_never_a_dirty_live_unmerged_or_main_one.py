#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (diagnostics flags a clean MERGED open worktree and an IDLE) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""1679a15fa85c — diagnostics flags a clean MERGED open worktree and an IDLE
unmerged worktree, but never a dirty / live-owned / unmerged / main one.

WHY (2026-12-31, operator): the worktree "close-on-merge" rule was only WRITTEN,
so five worktrees sat open on branches ALREADY merged into the integration branch
because NOTHING observed the rule. This pin proves the derived observation:
`diagnostics.worktree_issues()` raises
  * `evo.merged_worktree_open` for a worktree (never the main checkout) whose
    branch is already merged, is CLEAN and has NO live owner, and
  * `evo.worktree_idle_unmerged` for an UNMERGED worktree whose tip has been idle
    past `runtime.worktree_idle_age_days` (default 3) with no note,
while staying silent for a DIRTY merged tree, a LIVE-owned merged tree, a
recently-touched unmerged tree, and the main checkout. A DECLARED (noted) idle
tree goes silent too, and a clean repo yields nothing.

Deterministic: a throwaway git repo in a temp dir; no model, no network, no server.
Run: python3 tests/acceptance/1679a15fa85c_*.py
"""
import json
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
from longrun.util import paths as P         # noqa: E402

SRC = open(os.path.join(REPO, "src", "longrun", "core", "diagnostics.py"),
           encoding="utf-8").read()

_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _git(root, *args, env=None):
    e = dict(os.environ)
    e.update(_ENV)
    if env:
        e.update(env)
    return subprocess.run(["git", "-C", root, *args], capture_output=True,
                          text=True, env=e)


_OLD = {"GIT_COMMITTER_DATE": "2020-01-01T00:00:00",
        "GIT_AUTHOR_DATE": "2020-01-01T00:00:00"}

_TMP = tempfile.mkdtemp(prefix="lr-1679-")
repo = os.path.join(_TMP, "r")
os.makedirs(repo, exist_ok=True)
_git(repo, "init", "-q", "-b", "main")
open(os.path.join(repo, "a.txt"), "w").write("base\n")
_git(repo, "add", "-A")
_git(repo, "commit", "-q", "-m", "base")


def add_wt(name):
    p = os.path.join(_TMP, name)
    _git(repo, "worktree", "add", p, "-b", "evo/" + name)
    return p


# clean + merged, no owner -> evo.merged_worktree_open
wt_merged = add_wt("merged")
open(os.path.join(wt_merged, "m.txt"), "w").write("m\n")
_git(wt_merged, "add", "-A")
_git(wt_merged, "commit", "-q", "-m", "m")
_git(repo, "merge", "--no-ff", "-q", "-m", "merge evo/merged", "evo/merged")

# merged but DIRTY -> never flagged
wt_dirty = add_wt("dirty")
open(os.path.join(wt_dirty, "d.txt"), "w").write("d\n")
_git(wt_dirty, "add", "-A")
_git(wt_dirty, "commit", "-q", "-m", "d")
_git(repo, "merge", "--no-ff", "-q", "-m", "merge evo/dirty", "evo/dirty")
open(os.path.join(wt_dirty, "uncommitted.txt"), "w").write("wip\n")  # dirty now

# merged + clean + a LIVE owner -> never flagged
wt_live = add_wt("live")
open(os.path.join(wt_live, "l.txt"), "w").write("l\n")
_git(wt_live, "add", "-A")
_git(wt_live, "commit", "-q", "-m", "l")
_git(repo, "merge", "--no-ff", "-q", "-m", "merge evo/live", "evo/live")

# unmerged, recent tip -> evo.unmerged_branch only, never idle
wt_unmerged = add_wt("unmerged")
open(os.path.join(wt_unmerged, "u.txt"), "w").write("u\n")
_git(wt_unmerged, "add", "-A")
_git(wt_unmerged, "commit", "-q", "-m", "u")

# unmerged, OLD tip (idle), no note -> evo.unmerged_branch AND evo.worktree_idle_unmerged
wt_idle = add_wt("idle")
open(os.path.join(wt_idle, "i.txt"), "w").write("i\n")
_git(wt_idle, "add", "-A")
_git(wt_idle, "commit", "-q", "-m", "i", env=_OLD)

# Register a LIVE owner session for wt_live and make the runtime report it alive.
_owners = {os.path.realpath(wt_live): "pinsess"}
with open(os.path.join(P.DATA_DIR, "worktree_owners.json"), "w", encoding="utf-8") as fh:
    json.dump(_owners, fh)
from longrun.core import events as EV   # noqa: E402
_orig_active = EV.active_sessions
EV.active_sessions = lambda **kw: {"pinsess"}

try:
    issues = D.worktree_issues(repo)
    merged = [i for i in issues if i.get("code") == "evo.merged_worktree_open"]
    idle = [i for i in issues if i.get("code") == "evo.worktree_idle_unmerged"]
    unmerged = [i for i in issues if i.get("code") == "evo.unmerged_branch"]

    # A) merged-but-open: exactly the clean, unowned merged tree
    check("A1 exactly one evo.merged_worktree_open, naming evo/merged",
          len(merged) == 1 and "evo/merged" in (merged[0].get("title") or ""), issues)
    check("A2 it is a WARNING on the diagnostics panel and says the harness closes it",
          bool(merged) and merged[0].get("severity") == "warning"
          and merged[0].get("panel") == "diagnostics"
          and "harness closes it" in (merged[0].get("message") or ""), merged[0] if merged else None)
    merged_names = [i.get("title") for i in merged]
    check("A3 a DIRTY merged tree is NEVER flagged",
          all("evo/dirty" not in (t or "") for t in merged_names), merged_names)
    check("A4 a LIVE-owned merged tree is NEVER flagged",
          all("evo/live" not in (t or "") for t in merged_names), merged_names)
    check("A5 an UNMERGED tree is NEVER flagged as merged-open",
          all("evo/unmerged" not in (t or "") and "evo/idle" not in (t or "")
              for t in merged_names), merged_names)
    check("A6 the MAIN checkout is NEVER flagged",
          all("main" != (t or "") for t in merged_names), merged_names)

    # B) idle unmerged: only the old, note-less unmerged tree
    idle_names = [i.get("title") for i in idle]
    check("B1 exactly one evo.worktree_idle_unmerged, naming evo/idle",
          len(idle) == 1 and "evo/idle" in (idle[0].get("title") or ""), issues)
    check("B2 the recently-touched unmerged tree is NEVER idle-flagged",
          all("evo/unmerged" not in (t or "") for t in idle_names), idle_names)
    check("B3 the idle finding names the age and is actionable (never auto-closed)",
          bool(idle) and "idle" in (idle[0].get("title") or "").lower()
          and "merge it" in (idle[0].get("message") or "").lower(), idle[0] if idle else None)

    # C) the unmerged branch is still a first-class warning
    check("C1 both unmerged trees are evo.unmerged_branch warnings",
          any("evo/unmerged" in (i.get("title") or "") for i in unmerged)
          and any("evo/idle" in (i.get("title") or "") for i in unmerged), unmerged)

    # D) a DECLARED (noted) idle tree goes silent for the idle finding
    RG.note_add(repo, "evo/idle", "kept: waiting on upstream")
    issues2 = D.worktree_issues(repo)
    check("D1 a noted idle tree is DECLARED -> no evo.worktree_idle_unmerged",
          all(i.get("code") != "evo.worktree_idle_unmerged" for i in issues2), issues2)

    # E) the read-only helper agrees
    mg = RG.merged_open_worktrees(repo)
    check("E1 merged_open_worktrees returns ONLY the clean+unowned merged tree",
          [r.get("branch") for r in mg] == ["evo/merged"], mg)
finally:
    EV.active_sessions = _orig_active

# F) a clean repo (no dangling trees) yields no worktree findings
_TMP2 = tempfile.mkdtemp(prefix="lr-1679b-")
repo2 = os.path.join(_TMP2, "r2")
os.makedirs(repo2, exist_ok=True)
_git(repo2, "init", "-q", "-b", "main")
open(os.path.join(repo2, "a.txt"), "w").write("base\n")
_git(repo2, "add", "-A")
_git(repo2, "commit", "-q", "-m", "base")
check("F1 a clean repo yields NO worktree findings",
      D.worktree_issues(repo2) == [], D.worktree_issues(repo2))

# G) wiring: registered, declared once, config-bound
check("G1 worktree_issues is registered in collect()",
      '("worktrees", worktree_issues)' in SRC)
check("G2 the new codes are declared once each in the source",
      SRC.count('"evo.merged_worktree_open"') == 1
      and SRC.count('"evo.worktree_idle_unmerged"') == 1)
for cf in ("config/tools.yaml", "config/examples/tools.example.yaml"):
    txt = open(os.path.join(REPO, cf), encoding="utf-8").read()
    check("G3 %s carries runtime.worktree_idle_age_days" % cf,
          "worktree_idle_age_days:" in txt)
check("G4 the idle age is READ from config, never hardcoded",
      "_worktree_idle_age_days" in SRC and "worktree_idle_age_days" in SRC)
check("G5 the read-only helper lives in repogit",
      "def merged_open_worktrees(" in open(
          os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
          encoding="utf-8").read())

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
