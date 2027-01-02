#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the graph reads history in TOPO order, like Trae/GitLens.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""2b992e935980 — the graph reads history in TOPO order, like Trae/GitLens.

The operator (2026-12-18) put the panel's Source Control graph beside Trae's and
said it *"seems logically different"*. Same commits, two drawings: with
`--date-order` the window interleaved two live branches commit by commit
(`evo(branch)`, then the OTHER branch's merge, then the first branch's earlier
commit), while Trae/GitLens group every landing merge WITH the branch commits it
integrates. Measured on the real repo: `git log --topo-order` reproduced Trae's
row order exactly, `--date-order` reproduced the panel's.

Pinned here:
  * `repogit.log` reads the window in `--topo-order` (one home: the HTTP graph
    route AND the agent's `git.log` tool both call it) — no `--date-order` left;
  * EXECUTED on a throwaway repo whose two lanes carry interleaved commit dates:
    the returned order equals `git log --topo-order` and DIFFERS from the plain
    date walk, so reverting the flag fails this pin instead of passing it.

Deterministic, no server, no network.
Run: python3 tests/acceptance/2b992e935980_git_graph_reads_the_history_in_topo_order_so_a_landing_merge_sits_with_its_branch_commits_like_trae.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-2b992e935980-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def sh(*argv, cwd, env=None):
    e = dict(os.environ)
    e.update(env or {})
    p = subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True,
                       text=True, env=e)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


# --- 1. the source: one flag, one home ---------------------------------------
_SRC = open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"),
            encoding="utf-8").read()
check("repogit.log reads the graph window in --topo-order",
      'argv = ["log", "-n", str(n + 1), "--topo-order"]' in _SRC)
check("no --date-order left in the git readers",
      '"--date-order"' not in _SRC)

# --- 2. EXECUTED: two lanes, interleaved dates, one expected order -----------
root = os.path.join(TMP, "repo")
os.makedirs(root)
sh("init", "-q", "-b", "main", cwd=root)
for k, v in (("user.email", "2b992e935980@example.com"), ("user.name", "2b992e935980"),
             ("commit.gpgsign", "false")):
    sh("config", k, v, cwd=root)

_D = "2020-01-%02dT00:00:00"   # FIXED dates: the walk must not depend on now


def commit(msg, day, path, body):
    with open(os.path.join(root, path), "w", encoding="utf-8") as f:
        f.write(body)
    sh("add", path, cwd=root)
    env = {"GIT_AUTHOR_DATE": _D % day, "GIT_COMMITTER_DATE": _D % day}
    sh("commit", "-q", "-m", msg, "--no-gpg-sign", cwd=root, env=env)


commit("m0", 1, "f.txt", "a\n")
sh("branch", "feat/x", cwd=root)
commit("feat1", 2, "gb.txt", "b\n")          # on main, then kept as a lane tip
sh("branch", "feat/y", cwd=root)
commit("main1", 3, "f.txt", "c\n")
sh("checkout", "-q", "feat/x", cwd=root)
commit("feat2", 4, "gx.txt", "d\n")
# the worker's back-merge (the same shape the real `evo/*` landings leave)
sh("merge", "-q", "--no-ff", "--no-edit", "main", "--no-gpg-sign", cwd=root,
   env={"GIT_AUTHOR_DATE": _D % 5, "GIT_COMMITTER_DATE": _D % 5})
sh("checkout", "-q", "main", cwd=root)
commit("main2", 6, "f.txt", "e\n")
sh("merge", "-q", "--no-ff", "--no-edit", "feat/x", "--no-gpg-sign", cwd=root,
   env={"GIT_AUTHOR_DATE": _D % 7, "GIT_COMMITTER_DATE": _D % 7})

got = [c["subject"] for c in (G.log(root, limit=60, refs=True).get("commits") or [])]
topo = sh("log", "--topo-order", "--pretty=%s", "--branches", "--remotes",
          cwd=root)[1].splitlines()
plain = sh("log", "--pretty=%s", "--branches", "--remotes", cwd=root)[1].splitlines()
check("the probe is non-vacuous: the two walks differ on this history",
      topo != plain, "topo=%s plain=%s" % (topo, plain))
check("log() returns git's --topo-order (a landing merge sits with its branch)",
      got == topo, "got=%s topo=%s" % (got, topo))
check("log() no longer returns the date walk", got != plain, "got=%s plain=%s" % (got, plain))
check("the window is complete (nothing lost to the reorder)",
      sorted(got) == sorted(topo) and len(got) == 7, str(len(got)))

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
