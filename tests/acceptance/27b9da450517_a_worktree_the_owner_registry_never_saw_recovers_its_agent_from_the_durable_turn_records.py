#!/usr/bin/env python3
"""27b9da450517 — a worktree the owner registry never saw recovers its agent

WHY (measured 2026-12-09): the Source panel drew `external · superpowers` for a
worktree created OUTSIDE the harness ledger (a raw `git worktree add`, e.g. by an
editor skill), while a REAL Longrun session had worked in it. The operator:
*"non è vero, external superpowers è un wt isolato ma non c'è il nome dell'agente
longrun che se n'è occupato … nella codebase deve apparire il nome dell'agente, no
external superpowers"*. The turn is not lost — the harness records it twice — so the
owner is READ from those records, never guessed from a branch name.

Contract:
  A  `_owner_of` consults `recovered` AFTER the registry and BEFORE the path fallback,
     and reports `source="recovered"` with the other workers in `also`;
  B  `_recover_owners` reads the EVENT LOG (`tool.call` rows only, matched on the
     ARGS — a `git worktree list` prints every path in its OUTPUT and must NOT
     attribute anything) plus the EDIT JOURNAL (`data/edits/<session>.json`);
  C  the match is COMPONENT-exact: `evo-x` never collects the sessions of `evo-x-2`;
  D  a tree with no durable record keeps its honest fallback label (`trae · worktree`);
  E  BOTH row builders pass the recovered map, and the tool contract + the renderer
     name `owner_source: recovered` and `owner_others`.

Run: python3 tests/acceptance/27b9da450517_a_worktree_the_owner_registry_never_saw_recovers_its_agent_from_the_durable_turn_records.py
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="v-27b9da450517-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
for d in ("data", "cfg", "sessions", "edits"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


# --- A. `_owner_of` order: registry -> recovered -> path -------------------------
WTX, WTX2 = os.path.join(TMP, "evo-x"), os.path.join(TMP, "evo-x-2")
os.makedirs(WTX), os.makedirs(WTX2)
own = R._owner_of(WTX, {}, {WTX: ["sessA", "sessE"]})
check("A1 a recovered tree is a SESSION owner, source=recovered",
      own.get("kind") == "session" and own.get("source") == "recovered"
      and own.get("session") == "sessA", own)
check("A2 the other workers ride along in `also`", own.get("also") == ["sessE"], own)
own_reg = R._owner_of(WTX, {os.path.realpath(WTX): "sessZ"}, {WTX: ["sessA"]})
check("A3 the REGISTRY still wins over a recovery",
      own_reg.get("source") == "registry" and own_reg.get("session") == "sessZ", own_reg)
own_sp = R._owner_of(os.path.join(TMP, "clearly-unknown"), {}, {})
check("A4 no record at all -> the path fallback (never `unknown`)",
      own_sp.get("source") == "none" and own_sp.get("kind") == "main", own_sp)

# --- B/C. the durable scan over a synthetic log + journal ------------------------
_con = sqlite3.connect(os.environ["LONGRUN_DB"])
_con.execute("create table events (id integer primary key, ts real, kind text, data text)")
_rows = [
    (1.0, "tool.call", {"session": "sessA", "tool": "fs.edit",
                        "args": {"path": WTX + "/a.py"}}),
    (2.0, "tool.call", {"session": "sessB", "tool": "fs.write",
                        "args": {"path": WTX2 + "/b.py"}}),
    # A LISTING: the path is only in the OUTPUT/command echo, never in the args.
    (3.0, "tool.call", {"session": "sessC", "tool": "shell.exec",
                        "args": {"cmd": "git worktree list --porcelain"}}),
    (3.5, "tool.output", {"session": "sessD",
                          "output": "worktree %s\nworktree %s\n" % (WTX, WTX2)}),
    (3.6, "harness.inject", {"session": "sessD", "text": WTX + "/a.py changed"}),
]
for i, (ts, kind, payload) in enumerate(_rows, start=1):
    _con.execute("insert into events (id, ts, kind, data) values (?,?,?,?)",
                 (i, ts, kind, json.dumps(payload)))
_con.commit()
_con.close()
with open(os.path.join(os.environ["LONGRUN_EDITS_DIR"], "sessE.json"), "w") as fh:
    json.dump([{"ts": 5.0, "path": WTX + "/c.py", "action": "modified"}], fh)

R._RECOVER_CACHE.update({"ts": 0.0, "fp": None, "map": {}})
rec = R._recover_owners([WTX, WTX2])
check("B1 the event log names the session of a tool call that ACTED on the tree",
      (rec.get(os.path.realpath(WTX)) or [""])[0] == "sessA", rec)
check("B2 the edit journal adds the session that CHANGED a file there",
      (rec.get(os.path.realpath(WTX)) or []).index("sessE") > 0, rec)
check("B3 a LISTING (`git worktree list` output) never attributes a session",
      "sessC" not in (rec.get(os.path.realpath(WTX)) or [])
      and "sessD" not in (rec.get(os.path.realpath(WTX)) or []), rec)
check("C1 the boundary is component-exact: `evo-x` never collects `evo-x-2`",
      rec.get(os.path.realpath(WTX)) == ["sessA", "sessE"]
      and rec.get(os.path.realpath(WTX2)) == ["sessB"], rec)

# --- D. a tree with NO durable record keeps the honest fallback ------------------
R._RECOVER_CACHE.update({"ts": 0.0, "fp": None, "map": {}})
rec2 = R._recover_owners([os.path.join(TMP, "evo-never-touched")])
check("D1 a tree nobody recorded recovers NOTHING",
      rec2 == {}, rec2)
check("D2 ... so its label stays the honest fallback",
      R._owner_of("/home/u/.config/superpowers/worktrees/p/evo-never-touched",
                  {}, rec2).get("source") == "path", "")

# --- E. both builders + the contract + the renderer -----------------------------
rg = read("src/longrun/core/repogit.py")
check("E1 `worktrees_report` recovers for the non-primary trees and passes it on",
      "_recover_owners(" in rg.split("def worktree_wip(")[0]
      and "_owner_of(path, owners, recovered)" in rg
      and "def _owner_of(path, owners=None, recovered=None)" in rg, "")
_w = rg.split("def worktree_wip(")[1]
check("E2 `worktree_wip` (the panel payload) does the SAME",
      "_recover_owners(" in _w and "_owner_of(path, owners, recovered)" in _w, "")
check("E3 the main checkout is excluded from recovery (it is never an agent's)",
      "if i and w.get(\"path\")" in rg and "os.path.realpath(w.get(\"path\")) not in owners" in rg, "")
reg = read("src/longrun/tools/registry.py")
check("E4 the tool contract names the recovered source + owner_others",
      "recovered" in reg and "`owner_others`" in reg, "")
js = read("webui/assets/app/20-git.js")
check("E5 the WIP card tooltip lists every other worker",
      "wc.owner_others" in js, "")

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
