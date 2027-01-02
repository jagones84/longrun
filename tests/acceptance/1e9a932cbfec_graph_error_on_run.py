#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a failed plan is no longer SILENT: the run record carries its error (IR-3).) — pins wording/structure/call-shape in agent, core, util; drift reddens it with the behaviour intact
"""1e9a932cbfec — a failed plan is no longer SILENT: the run record carries its error (IR-3).

The integration audit (2026-11-30) found `graph.error` emitted at 8 sites with NO
consumer — a planner/finalize failure during a chat showed nothing live, and even
`forge.py events` only saw it while the event log still held the row (it is a
PRUNED replay buffer, not an archive). The run RECORD is the durable home.

Contract pinned here:
  A  a `graph.error` naming a run writes the run's `error` column — durable, read
     back through `get_run_trace` (the surface `/api/runs/<id>/trace` and
     `forge.py runs trace <ID>` read)
  B  a `graph.error` with NO run (e.g. the transcript-persist site) touches no run
  C  `runs_summary` carries `error` for every row (None when the run had none)
  D  a `runs` table created BEFORE this revision gains the `error` column on open,
     and its existing rows survive the migration
  E  the two source seams exist (the choke-point write; the two readers)
"""
import os
import sqlite3
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="sf-v1342-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(_TMP, _k)
    os.makedirs(os.path.join(_TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(_TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(_TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

# --- D: seed a runs table WITHOUT `error` BEFORE events opens the DB ----------
_old_ddl = ("CREATE TABLE runs (id TEXT PRIMARY KEY, kind TEXT, goal TEXT, model TEXT, "
            "ts REAL, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL, status TEXT, "
            "spans TEXT DEFAULT '[]')")
_conn = sqlite3.connect(os.environ["LONGRUN_DB"])
_conn.execute(_old_ddl)
_conn.execute("INSERT INTO runs(id, kind, goal, ts, status) VALUES('legacy','chat','g',1.0,'done')")
_conn.commit()
_conn.close()

from longrun.core import events  # noqa: E402
from longrun.util import tracing  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# --- D: the migration adds the column, the legacy row survives ----------------
_cols = {r[1] for r in events.db().execute("PRAGMA table_info(runs)").fetchall()}
check("D1 opening the DB adds the `error` column to a pre-existing table",
      "error" in _cols, sorted(_cols))
_legacy = events.db().execute("SELECT goal, status FROM runs WHERE id='legacy'").fetchone()
check("D2 the legacy row is untouched by the migration",
      _legacy == ("g", "done"), _legacy)

# --- A: a graph.error naming a run lands on that run --------------------------
tr = tracing.RunTrace("chat", goal="plan the work")
events.publish("graph.error", run=tr.id, error="planner call failed: model unavailable")
rec = tracing.get_run_trace(tr.id)
check("A1 get_run_trace returns the recorded error",
      rec is not None and rec.get("error") == "planner call failed: model unavailable",
      rec and rec.get("error"))
check("A2 the durable COLUMN holds it (not only the event feed)",
      events.db().execute("SELECT error FROM runs WHERE id=?", (tr.id,)).fetchone()[0]
      == "planner call failed: model unavailable")

# a run that never errored reads None, never a missing key
_clean = tracing.RunTrace("chat", goal="fine")
check("A3 a run with no error reads None",
      tracing.get_run_trace(_clean.id).get("error") is None)

# --- B: a graph.error with no run touches nothing -----------------------------
events.publish("graph.error", error="disk full")
_legacy_err = events.db().execute("SELECT error FROM runs WHERE id='legacy'").fetchone()[0]
check("B1 a run-less graph.error leaves every run untouched", _legacy_err is None, _legacy_err)

# --- truncation guard ---------------------------------------------------------
_big = "x" * 5000
events.publish("graph.error", run=_clean.id, error=_big)
_stored = events.db().execute("SELECT error FROM runs WHERE id=?", (_clean.id,)).fetchone()[0]
check("A4 a huge error is bounded, never stored unbounded",
      len(_stored) == 2000, len(_stored))

# --- C: runs_summary carries the field for every row --------------------------
_sum = {r["run_id"]: r for r in tracing.runs_summary(50)}
check("C1 runs_summary exposes `error` on every row",
      all("error" in r for r in _sum.values()), list(_sum)[:3])
check("C2 the recorded run shows its error in the summary",
      _sum.get(tr.id, {}).get("error") == "planner call failed: model unavailable")

# --- E: the source seams ------------------------------------------------------
ev = open(os.path.join(REPO, "src", "longrun", "core", "events.py"), encoding="utf-8").read()
check("E1 publish is the choke point that writes the run error",
      'kind == "graph.error" and data.get("run")' in ev
      and 'UPDATE runs SET error=?' in ev)
tr_src = open(os.path.join(REPO, "src", "longrun", "util", "tracing.py"), encoding="utf-8").read()
check("E2 both readers select the error column",
      tr_src.count(", error") >= 2 and '"error": row[10]' in tr_src
      and '"error": r[9]' in tr_src)

# The two sites that passed `kind=` as a PAYLOAD kwarg collided with publish's own
# positional `kind` (TypeError) — one raised inside its handler, the other was
# swallowed, so neither ever emitted. Both now carry the marker as `what`.
ag = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
check("E3 no graph.error site collides with publish's `kind` argument",
      'publish("graph.error", kind=' not in ag
      and 'publish("graph.error", what="transcript.persist"' in ag
      and 'publish("graph.error", run=trace.id, what="agent.crash"' in ag)

print("\n---\nv1342: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
