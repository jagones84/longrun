#!/usr/bin/env python3
"""867433f9a24d — a session's created worktree is the base for its RELATIVE paths.

2026-12-31 (tool-efficiency). A session that creates a linked git worktree had to
prefix EVERY follow-up command with `cd <worktree> &&` (a job measured ~594 such
hops). Recording the created tree as the session's ACTIVE worktree makes
`registry.resolve_path` and `api_v02._inject_workspace` use it as the base for
RELATIVE paths — so an agent works inside its own tree with no `cd` and no
restated absolute path.

  A  set_session_worktree persists the realpath on the session
  B  a RELATIVE path resolves under the worktree for that session
  C  an ABSOLUTE path is untouched by the worktree (byte-identical resolution)
  D  a session with NO worktree resolves under the repo, exactly as before
  E  an explicit `base` still WINS over the worktree
  F  the reporting door swaps the workspace for the worktree, and leaves a
     no-worktree session byte-for-byte
  G  clearing the field restores the previous behavior

Deterministic: temp dirs; no git, no network, no model.
Run: python3 tests/acceptance/867433f9a24d_a_session_s_created_git_worktree_becomes_the_base_for_its_relative_fs_and_shell_paths.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-wt-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for _d in ("cfg", "sessions", "data"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG  # noqa: E402
REG._external_tools = lambda: {}   # never spawn an MCP client in a test

from longrun.memory import stores as ST  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


WS = os.path.join(TMP, "ws")
WT = os.path.join(TMP, "wt")
os.makedirs(WS, exist_ok=True)
os.makedirs(WT, exist_ok=True)
WT_REAL = os.path.realpath(WT)

ST.get_or_create_session("pinwt1", workspace=WS)
ST.get_or_create_session("pinwt2", workspace=WS)

# A — the writer persists the realpath.
check("A1 set_session_worktree returns True", ST.set_session_worktree("pinwt1", WT) is True)
check("A2 the realpath is stored on the session",
      (ST.load_session("pinwt1") or {}).get("worktree") == WT_REAL,
      (ST.load_session("pinwt1") or {}).get("worktree"))

# B — a relative path resolves under the worktree.
p, err = REG.resolve_path("rel.txt", ["."], base=None, session="pinwt1")
check("B1 a relative path resolves inside the session worktree",
      err is None and p == os.path.realpath(os.path.join(WT_REAL, "rel.txt")), (p, err))

# C — an absolute path is untouched by the worktree.
ABS = os.path.realpath(os.path.join(REPO, "src"))
pa, ea = REG.resolve_path(ABS, ["."], base=None, session="pinwt1")
pb, eb = REG.resolve_path(ABS, ["."], base=None, session=None)
check("C1 an absolute path is unchanged by the worktree",
      (pa, ea) == (pb, eb), (pa, ea, pb, eb))

# D — a session with no worktree keeps the repo base.
pn, en = REG.resolve_path("rel.txt", ["."], base=None, session="pinwt2")
check("D1 a session with no worktree resolves under the repo",
      en is None and pn == os.path.realpath(os.path.join(REPO, "rel.txt")), (pn, en))

# E — an explicit base wins over the worktree.
pe, ee = REG.resolve_path("rel.txt", ["."], base=WS, session="pinwt1")
check("E1 an explicit base still wins over the worktree",
      ee is None and pe == os.path.realpath(os.path.join(WS, "rel.txt")), (pe, ee))

# F — the reporting door.
from longrun.core import api_v02 as API  # noqa: E402
disp_wt, _ = API._inject_workspace("fs.read", {}, WS, session="pinwt1")
check("F1 the dispatch workspace becomes the worktree for a worktree session",
      disp_wt.get("workspace") == WT_REAL, disp_wt)
disp_no, _ = API._inject_workspace("fs.read", {}, WS, session="pinwt2")
check("F2 a session with no worktree keeps the session workspace",
      disp_no.get("workspace") == WS, disp_no)
disp_exp, _ = API._inject_workspace("fs.read", {"workspace": WS}, WS, session="pinwt1")
check("F3 an explicit workspace is never overridden",
      disp_exp.get("workspace") == WS, disp_exp)

# G — clearing the field drops the worktree.
ST.set_session_worktree("pinwt1", "")
pc, ec = REG.resolve_path("rel.txt", ["."], base=None, session="pinwt1")
check("G1 clearing the worktree restores the repo base",
      ec is None and pc == os.path.realpath(os.path.join(REPO, "rel.txt")), (pc, ec))

print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
