#!/usr/bin/env python3
"""f7195911f196 — lesson team field round trips through consolidate and the reflect write path

WHY: distilled lessons (agent.note records) and their consolidation
(harness/checks/guideline_budget.consolidate) carried no team attribution:
a lesson learned by one team could not be told apart from another team's.
The `team` field is optional metadata: when present (string) it is stored on
the lesson record and preserved unchanged by consolidate(); when absent
(None / missing) the record and the consolidated output behave exactly as
before, and prompt surfacing ignores the field.

Run: python3 tests/acceptance/f7195911f196_lesson_team_field_round_trips_through_consolidate_and_the_reflect_write_path.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-team-")
for _k, _v in (("LONGRUN_DATA_DIR", "data"), ("LONGRUN_CONFIG_DIR", "cfg"),
               ("LONGRUN_SESSIONS_DIR", "sessions"), ("LONGRUN_RUNS_DIR", "runs"),
               ("LONGRUN_DB", "events.db"), ("LONGRUN_GRAPH_DIR", "graphs"),
               ("LONGRUN_EDITS_DIR", "edits"), ("LONGRUN_PROJECTS_DIR", "projects")):
    os.environ[_k] = os.path.join(TMP, _v)
sys.path.insert(0, os.path.join(REPO, "src"))

# `server` must be imported FIRST (same import order as 377d333f602b).
from longrun.core import server  # noqa: E402,F401
from longrun.agent import agent as A  # noqa: E402
from longrun.harness.checks import guideline_budget  # noqa: E402
from longrun.memory import memory  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# --- A. consolidate(): a teamed lesson round-trips with team intact ----------
cons = guideline_budget.consolidate(
    [{"text": "pass an explicit page limit", "outcome": "success",
      "source_task": "t1", "team": "alpha"}])
g = cons["guidelines"][0] if cons["guidelines"] else {}
check("A1 teamed lesson consolidates losslessly",
      cons["lossless"] and cons["conserved"] == 1 and g.get("support") == 1, cons)
check("A2 team survives consolidate unchanged", g.get("team") == "alpha", g)

# --- B. no team: output identical to the pre-field shape ---------------------
cons = guideline_budget.consolidate(
    [{"text": "resolve the entity by id", "outcome": "failure",
      "source_task": "t2"},
     {"text": "resolve the entity by id", "outcome": "failure",
      "source_task": "t2", "team": None}])
g = cons["guidelines"][0] if len(cons["guidelines"]) == 1 else {}
check("B1 team-less and team=None lessons merge as before",
      cons["lossless"] and cons["conserved"] == 2 and g.get("support") == 2, cons)
check("B2 no-team guideline has the exact pre-field keys and no team",
      set(g) == {"key", "text", "support", "polarity", "sources"}
      and g.get("team") is None, g)

# --- C. mixed set: no crash, no cross-contamination --------------------------
lessons = [
    {"text": "same lesson", "outcome": "success", "source_task": "t1", "team": "alpha"},
    {"text": "same lesson", "outcome": "success", "source_task": "t1", "team": "alpha"},
    {"text": "same lesson", "outcome": "success", "source_task": "t2", "team": "beta"},
    {"text": "same lesson", "outcome": "success", "source_task": "t3"},
    {"text": "other lesson", "outcome": "failure", "source_task": "t4", "team": "alpha"},
]
try:
    cons = guideline_budget.consolidate(lessons)
    crashed = False
except Exception as exc:  # noqa: BLE001
    cons, crashed = {}, exc
check("C1 mixed set consolidates without crash", not crashed, crashed)
check("C2 support is conserved over the mixed set",
      cons.get("lossless") and cons.get("conserved") == len(lessons), cons)
by_team = {}
for row in cons.get("guidelines") or []:
    by_team.setdefault((row.get("text"), row.get("team")), row)
alpha = by_team.get(("same lesson", "alpha")) or {}
beta = by_team.get(("same lesson", "beta")) or {}
plain = by_team.get(("same lesson", None)) or {}
check("C3 each team keeps its own support and sources",
      alpha.get("support") == 2 and alpha.get("sources") == ["t1"]
      and beta.get("support") == 1 and beta.get("sources") == ["t2"]
      and plain.get("support") == 1 and plain.get("sources") == ["t3"],
      cons.get("guidelines"))
check("C4 no guideline carries another team's sources",
      all(not ({"t2", "t3"} & set(r.get("sources") or []))
          for r in cons.get("guidelines") or [] if r.get("team") == "alpha"),
      cons.get("guidelines"))

# --- D. write path: memory.store and maybe_reflect carry the field -----------
rec = memory.store("agent.note", "team field store probe unique lesson",
                   session="team-pin", source="reflect", team="beta")
check("D1 store() returns the record with team intact",
      rec.get("team") == "beta", rec)
back = [r for r in memory.query(kind="agent.note", limit=50)
        if "team field store probe" in str(r.get("content") or "")]
check("D2 team survives the on-disk round-trip",
      bool(back) and back[0].get("team") == "beta", back[:1])
rec_plain = memory.store("agent.note", "team field plain probe unique lesson",
                         session="team-pin", source="reflect")
check("D3 store() without team stores no team (not the string 'None')",
      rec_plain.get("team") in (None, ""), rec_plain)

_lessons = iter(["reflect team probe lesson one", "reflect plain probe lesson two"])


def _fake_stream(msgs, model, on_delta, timeout=60, cancel=None):
    return next(_lessons), None


_orig = A.router_stream
A.router_stream = _fake_stream
try:
    A._REFLECT_LATEST.clear()
    try:
        A.maybe_reflect({"id": "S-team", "tool_cards": []}, "goal", "answer", True,
                        team="alpha")
        reflect_err = None
    except TypeError as exc:
        reflect_err = exc
    check("D4 maybe_reflect accepts an optional team", reflect_err is None, reflect_err)
    teamed = [r for r in memory.query(kind="agent.note", limit=50)
              if "reflect team probe" in str(r.get("content") or "")]
    check("D5 the distilled lesson is stored with its team",
          bool(teamed) and teamed[0].get("team") == "alpha", teamed[:1])
    A._REFLECT_LATEST.clear()
    A.maybe_reflect({"id": "S-plain", "tool_cards": []}, "goal", "answer", True)
    plain = [r for r in memory.query(kind="agent.note", limit=50)
             if "reflect plain probe" in str(r.get("content") or "")]
    check("D6 maybe_reflect without team stores no team",
          bool(plain) and plain[0].get("team") in (None, ""), plain[:1])
finally:
    A.router_stream = _orig

# --- E. consolidate sort: equal support/key ties break by team ---------------
# Review finding 2026-12-21: the sort had no team tie-break, so the order of
# same-key/same-support guidelines depended on input order. Beta is fed FIRST;
# canonical output must still order alpha before beta, dropping no lesson.
cons_tie = guideline_budget.consolidate(
    [{"text": "tie lesson canonical order", "outcome": "success",
      "source_task": "tb", "team": "beta"},
     {"text": "tie lesson canonical order", "outcome": "success",
      "source_task": "ta", "team": "alpha"}])
check("E1 consolidate tie-breaks equal support/key by team (canonical order)",
      [r.get("team") for r in cons_tie["guidelines"]] == ["alpha", "beta"],
      cons_tie.get("guidelines"))
check("E2 tie case drops no lesson",
      cons_tie["lossless"] and cons_tie["conserved"] == 2, cons_tie)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
