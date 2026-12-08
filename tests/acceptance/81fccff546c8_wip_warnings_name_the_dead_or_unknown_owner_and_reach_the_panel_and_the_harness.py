#!/usr/bin/env python3
"""81fccff546c8 — WIP warnings name the dead/unknown owner and reach the panel and the harness

WHY: the operator (2026-12-08): *"se un WIP è in run da un agente va messo l'agente e lo
status run/idle … e warning visibili nel source panel … all'harness che manda messaggio,
così come i merging errors/conflicts"*. A DIRTY worktree whose owner is dead or unknown
is uncommitted work nobody will finish; it must be a WARNING, not something discovered
later. ONE list (`repogit.wip_warnings`) backs the tool, the panel and the harness notice.

Contract:
  A  the classifier: orphan-wip (dead session owner) and unowned-wip (no session), while a
     clean tree, a LIVE owner and the operator's MAIN checkout never warn;
  B  EXECUTED on real worktrees: a dirty session tree with an EMPTY live set is reported
     `orphan-wip`, a dirty ownerless tree `unowned-wip`, and every report row carries
     `agent_id` + `warn`;
  C  the panel and the harness consume the SAME list (static wiring).

Run: python3 tests/acceptance/81fccff546c8_wip_warnings_name_the_dead_or_unknown_owner_and_reach_the_panel_and_the_harness.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as RG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# --- A. the classifier, on rows shaped exactly like the report --------------------
rows = [
    {"path": "/a", "branch": "evo/dead", "owner": "session", "session": "s1",
     "dirty": 2, "alive": False, "main": False},
    {"path": "/b", "branch": "detached", "owner": "agent", "session": "",
     "dirty": 1, "alive": None, "main": False},
    {"path": "/c", "branch": "evo/live", "owner": "session", "session": "s2",
     "dirty": 3, "alive": True, "main": False},
    {"path": "/d", "branch": "evo/clean", "owner": "session", "session": "s3",
     "dirty": 0, "alive": False, "main": False},
    {"path": "/e", "branch": "main", "owner": "main", "session": "",
     "dirty": 5, "alive": None, "main": True},
]
a = RG.wip_warnings(rows)
_k = sorted(w["kind"] for w in a)
check("A1 a DEAD session owner with uncommitted files is `orphan-wip`",
      "orphan-wip" in _k, _k)
check("A2 an ownerless dirty tree is `unowned-wip`", "unowned-wip" in _k, _k)
check("A3 a LIVE owner, a clean tree and the MAIN checkout never warn",
      len(a) == 2, [w.get("branch") for w in a])
check("A4 every warning carries a one-line summary naming the branch and the count",
      all(w.get("summary") and "uncommitted" in w["summary"] for w in a), a)

# --- B. EXECUTED over REAL worktrees --------------------------------------------
if shutil.which("git"):
    tmp = tempfile.mkdtemp(prefix="sf-wipwarn-")
    try:
        repo = os.path.join(tmp, "r")
        os.makedirs(repo)
        SID = "abcdef123456"

        def g(root, *args):
            return subprocess.run(["git", "-C", root] + list(args),
                                  capture_output=True, text=True)

        g(repo, "init", "-q", "-b", "main")
        g(repo, "config", "user.email", "t@t")
        g(repo, "config", "user.name", "t")
        with open(os.path.join(repo, "f"), "w") as fh:
            fh.write("base\n")
        g(repo, "add", "f")
        g(repo, "commit", "-qm", "base")

        # an ORPHANED session tree: its path carries the session id (the owner fallback)
        wt_dead = os.path.join(tmp, "evo-worktrees", SID, "evo-dead")
        os.makedirs(os.path.dirname(wt_dead), exist_ok=True)
        g(repo, "worktree", "add", wt_dead, "-b", "evo/dead")
        with open(os.path.join(wt_dead, "f"), "a") as fh:
            fh.write("uncommitted\n")

        # an OWNERLESS tree: a superpowers agent path with no session in the registry
        wt_agent = os.path.join(tmp, "superpowers", "worktrees", "proj", "tree")
        os.makedirs(os.path.dirname(wt_agent), exist_ok=True)
        g(repo, "worktree", "add", wt_agent, "-b", "evo/agent")
        with open(os.path.join(wt_agent, "g"), "w") as fh:
            fh.write("uncommitted\n")

        rep = RG.worktrees_report(repo, alive_sids=set())   # runtime says: nobody alive
        by_branch = {r["branch"]: r for r in rep["worktrees"]}
        check("B1 the dead session tree reads orphan-wip",
              "orphan-wip" in [w["kind"] for w in rep["warnings"]
                               if w["branch"] == "evo/dead"], rep.get("warnings"))
        check("B2 the ownerless tree reads unowned-wip",
              "unowned-wip" in [w["kind"] for w in rep["warnings"]
                                if w["branch"] == "evo/agent"], rep.get("warnings"))
        check("B3 the report advertises the list (`warning` bool + rows)",
              rep.get("warning") is True and len(rep.get("warnings") or []) == 2,
              rep.get("warnings"))
        check("B4 every row carries `agent_id` and `warn`",
              all("agent_id" in r and "warn" in r for r in rep["worktrees"]),
              rep["worktrees"])
        check("B5 the warned row's `warn` is the SAME summary the list carries",
              by_branch["evo/dead"].get("warn") in
              [w["summary"] for w in rep["warnings"]], by_branch["evo/dead"])
        check("B6 a clean tree has no warn",
              by_branch["main"].get("warn") == "", by_branch["main"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
else:
    print("SKIP git: not installed (the executed WIP-warning check cannot run here)")

# --- C. ONE list, consumed by the panel and the harness -------------------------
js = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()
agent = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
check("C1 the graph payload carries the SAME list",
      'out["wip_warnings"] = repogit.wip_warnings(' in api, "")
check("C2 the WIP card marks itself and the graph says the count",
      "wc.warn" in js and "git-wipwarn" in js, "")
check("C3 the harness OPENS a turn with the warning, deduped and reset",
      "_rgw.worktrees_report(_ctop)" in agent and '"wip-warning"' in agent
      and 'sess.pop("git_wip_seen", None)' in agent, "")

# --- D. the LIVE path (alive_sids=None) must TRUST an EMPTY runtime, not a warm file --
# Measured 2026-12-08: `_saw_runtime` was computed before defaulting and left False on a
# SUCCESSFUL runtime read, so the panel (which passes None) fell back to the session-file
# mtime and still read "A1 · architect · working" with nobody in a turn.
_rgsrc = open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
              encoding="utf-8").read()


def _runtime_flags(fn_name, next_name):
    seg = _rgsrc[_rgsrc.find("def " + fn_name):_rgsrc.find("def " + next_name)]
    return seg


_wrep = _runtime_flags("worktrees_report", "worktree_wip")
_wwip = _runtime_flags("worktree_wip", "workchanges")
for label, seg in (("worktrees_report", _wrep), ("worktree_wip", _wwip)):
    t = seg.find("_saw_runtime = True")
    n = seg.find("if alive_sids is None")
    f = seg.find("_saw_runtime = False")
    check("D1 %s: the runtime flag starts TRUE and only a FAILED read turns it off"
          % label, t >= 0 and n > t and f > n, (t, n, f))

ok = sum(RESULTS)
print("\n%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
