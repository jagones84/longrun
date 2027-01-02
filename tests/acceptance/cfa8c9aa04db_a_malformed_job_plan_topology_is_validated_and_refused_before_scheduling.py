#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a malformed job plan topology is validated and reported before scheduling) — pins wording/structure/call-shape in orchestrate, src/longrun/orchestrate; drift reddens it with the behaviour intact
"""cfa8c9aa04db — a malformed job plan topology is validated and reported before scheduling

WHY: the coordinator DECLARES the order of its workers in prose ("(after AX)")
and `orchestrate.jobs` merges that into the effective `{agent: [deps]}` DAG that
orders the subjobs (`parse_plan_deps` -> `merge_deps` -> `plan_subjobs`/
`_schedule`). Nothing validated that DAG first, so a malformed plan was absorbed
in SILENCE: `_schedule` pre-satisfies a dep id outside the team (it never
blocks), `waves` breaks a cycle, and a self-dependency only surfaced as a late
"dependency never satisfied". The operator never learned the declared order was
impossible. G3 puts ONE gate in front of the scheduler: validate the effective
DAG (unknown ids, self-deps, cycle), drop the edges that can never fire so the
schedule still proceeds, and report it (`plan.topology` event + stderr).

The pure validator lives in `longrun.util.dag` (the shared graph home); the
`orchestrate.jobs` seam is checked by source order.

Deterministic, no model, no network (the pure validator needs neither).

Run: python3 tests/acceptance/cfa8c9aa04db_a_malformed_job_plan_topology_is_validated_and_refused_before_scheduling.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-cfa8-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import dag                       # noqa: E402

validate = getattr(dag, "validate", None)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A: the validator exists -------------------------------------------------
check("A1 dag.validate exists", callable(validate))

if callable(validate):
    # ---- B: a WELL-FORMED plan validates ok and is returned unchanged --------
    _items = ["A1", "A2", "A3"]
    _deps = {"A2": ["A1"], "A3": ["A2"]}
    _r = validate(_items, _deps)
    check("B1 a well-formed DAG is ok", _r["ok"] is True, _r)
    check("B2 nodes are preserved in order", _r["nodes"] == _items, _r.get("nodes"))
    check("B3 the dep edge count is right", _r["edges"] == 2, _r.get("edges"))
    check("B4 the chain A1->A2->A3 is three waves deep", _r["waves"] == 3, _r.get("waves"))
    check("B5 a valid plan has no unknown / self / cycle",
          _r["unknown"] == [] and _r["self_deps"] == [] and _r["cycle"] is False, _r)
    check("B6 a valid plan's deps are returned byte-identical",
          _r["deps"] == {"A1": [], "A2": ["A1"], "A3": ["A2"]}, _r.get("deps"))

    # ---- C: an UNKNOWN dep id is flagged and dropped -------------------------
    _r = validate(["A1", "A2"], {"A2": ["A1", "A9"]})
    check("C1 a dep id outside the team is not ok", _r["ok"] is False, _r)
    check("C2 the unknown id is listed", _r["unknown"] == ["A9"], _r.get("unknown"))
    check("C3 the unknown edge is dropped so the schedule can proceed",
          _r["deps"] == {"A1": [], "A2": ["A1"]}, _r.get("deps"))
    check("C4 the dropped edge does not count", _r["edges"] == 1, _r.get("edges"))

    # ---- D: a SELF-dependency is flagged and dropped -------------------------
    _r = validate(["A1", "A2"], {"A1": ["A1"], "A2": []})
    check("D1 a self-dependency is not ok", _r["ok"] is False, _r)
    check("D2 the self-dep id is listed", _r["self_deps"] == ["A1"], _r.get("self_deps"))
    check("D3 the self-edge is dropped (the worker is no longer wedged)",
          _r["deps"] == {"A1": [], "A2": []}, _r.get("deps"))
    check("D4 a pure self-dep is not reported as a cycle", _r["cycle"] is False, _r)

    # ---- E: a CYCLE is reported (and NOT silently repaired) ------------------
    _r = validate(["A1", "A2"], {"A1": ["A2"], "A2": ["A1"]})
    check("E1 a dependency cycle is not ok", _r["ok"] is False, _r)
    check("E2 the cycle is reported", _r["cycle"] is True, _r.get("cycle"))
    check("E3 a cycle's edges are kept (repair needs a policy, not a guess)",
          _r["deps"] == {"A1": ["A2"], "A2": ["A1"]}, _r.get("deps"))

    # ---- F: duplicates collapse, edges are counted once ----------------------
    _r = validate(["A1", "A2"], {"A2": ["A1", "A1"]})
    check("F1 a duplicate dep collapses", _r["deps"] == {"A1": [], "A2": ["A1"]}, _r.get("deps"))
    check("F2 a duplicated edge counts once", _r["edges"] == 1, _r.get("edges"))

    # ---- G: empty / missing inputs never raise -------------------------------
    _r = validate([], {})
    check("G1 an empty graph is trivially ok",
          _r["ok"] is True and _r["edges"] == 0 and _r["waves"] == 0, _r)
    _r = validate(["A1"], {})
    check("G2 a graph with no deps is a single wave",
          _r["ok"] is True and _r["waves"] == 1, _r)
    _r = validate(["A1", "A2"], None)
    check("G3 a None deps map never raises and validates ok",
          _r["ok"] is True and _r["deps"] == {"A1": [], "A2": []}, _r)
    _r = validate(["A1", "A2"], {"A2": "A1"})
    check("G4 a STRING dep value is one dep, not per-character",
          _r["ok"] is True and _r["deps"].get("A2") == ["A1"], _r)
else:
    for n in ("B1 a well-formed DAG is ok", "C1 a dep id outside the team is not ok",
              "D1 a self-dependency is not ok", "E1 a dependency cycle is not ok",
              "F1 a duplicate dep collapses", "G1 an empty graph is trivially ok"):
        check(n, False, "dag.validate missing")


# ---- H: source locks — the jobs.py seam runs the gate BEFORE scheduling ------
def _read(*parts):
    try:
        with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


_JOBS = _read("src", "longrun", "orchestrate", "jobs.py")
check("H1 jobs.py imports the topology validator from util.dag",
      "from longrun.util.dag import validate as _dag_validate" in _JOBS)
check("H2 the gate validates the EFFECTIVE dep DAG before scheduling",
      "_dag_validate(list(sessions.keys()), deps)" in _JOBS)
check("H3 the census is published as a plan.topology event",
      '_publish("plan.topology"' in _JOBS)
check("H4 the gate runs BEFORE plan_subjobs builds the subjobs",
      0 <= _JOBS.find("_dag_validate(list(sessions.keys()), deps)")
      < _JOBS.find("subs = plan_subjobs("))
check("H5 a malformed plan is logged loudly on stderr",
      "malformed plan topology" in _JOBS)
check("H6 the schedule proceeds on the CLEANED dep map (warn-and-proceed)",
      'deps = _topo["deps"]' in _JOBS)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
