#!/usr/bin/env python3
"""337b68fe1569 — a session is not limited to ONE subagent (BUG-028)

WHY (live CRITICAL, 2026-12-13): the harness teaches "batch independent
subagents", but a session that spawned ONE child refused every later spawn with
"delegation authority unavailable (fail-closed)". Cause: `spawn` recorded the
CHILD's depth under the SESSION key (`_DEPTH[session] = depth`). The dispatcher
(`session_jobs._depth(sid) + 1`) and the `batch` tool (`agent.py`:
`depth_of(sess["id"]) + 1`) compute the next child's depth from the session, so
the session read one level deeper on EVERY spawn: depth grew 1,2,3… and the
fail-closed gate (`parent_allow is None and _parent_depth > 0`) fired from the
second spawn on. A plain session has no org role, so `api_v02.session_scope`
returns (None, None) → the gate always fired. ONE subagent per session, forever.

Contract pinned here:
  A) THREE consecutive dispatcher-style spawns from the SAME plain session ALL
     succeed (one subagent is not the cap);
  B) the session's own depth stays 0 (never the child's depth), so the failure
     mode cannot come back;
  C) the fail-closed gate still fires for a genuinely nested parent, so BUG-004's
     "reachable from both keyings" is preserved, not weakened.

Deterministic: no model, no network, no server; `agent_run_v2` is a fake that
finishes immediately, exactly as `c587f34ed661` does.
Run: python3 tests/acceptance/337b68fe1569_a_session_is_not_limited_to_one_subagent_when_session_depth_is_recorded_under_the_session_key_bug_028.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="pf-028-")
for _key in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "DATA_DIR", "THREADS_DIR", "COSTS_DIR", "MEMORY_DIR",
             "SUBAGENT_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key)
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry                # noqa: E402
registry._external_tools = lambda: {}             # noqa: E731
from longrun.core import api_v02                  # noqa: E402
from longrun.agent import subagent as SUB         # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SUB.load_cfg._cache = {"roles": {}}
SUB.load_cfg._load_error = None
api_v02.agent_run_v2 = lambda *a, **k: {"ok": True, "status": "done",
                                        "summary": "fake child", "trace": []}
SUB._DEPTH.clear()
SUB._running.clear()
for _attr in ("_AUTH", "_SPAWN_COUNT"):
    if hasattr(SUB, _attr):
        getattr(SUB, _attr).clear()

SESSION = "sess-plain"          # a plain chat session: no org role

# ---- A) every spawn from one session succeeds (this is the bug) -------------
spawns = []
for _i in range(3):
    # EXACTLY what session_jobs.py and agent.py's `batch` do:
    #   spawn(..., parent_run_id=S, depth=depth_of(S) + 1, session=S)
    out = SUB.spawn("child %d" % _i, parent_run_id=SESSION, max_steps=1,
                    depth=SUB.depth_of(SESSION) + 1, session=SESSION)
    spawns.append(out)
    if out.get("subagent_id"):
        SUB.collect(out["subagent_id"], timeout=10)

check("A three spawns in a row from ONE plain session all succeed",
      all(s.get("subagent_id") for s in spawns),
      [s.get("error") for s in spawns if not s.get("subagent_id")])
check("B the session's own depth stays 0 (never the child's depth)",
      SUB.depth_of(SESSION) == 0, SUB.depth_of(SESSION))

# ---- C) BUG-004 preserved: a nested parent with no grant still fails closed --
SUB._DEPTH["nested-parent"] = 1
res = SUB.spawn("orphan child", parent_run_id="nested-parent", max_steps=1,
                depth=SUB.depth_of("nested-parent") + 1, session="nested-parent")
check("C a nested parent with no resolvable grant still refuses (fail-closed)",
      not res.get("subagent_id") and "fail-closed" in str(res.get("error")),
      res.get("error"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
