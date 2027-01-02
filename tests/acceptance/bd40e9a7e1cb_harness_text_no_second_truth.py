#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the harness stops re-pasting the plan, and a chat-only request is not a file.) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""bd40e9a7e1cb — the harness stops re-pasting the plan, and a chat-only request is not a file.

Two defects measured in session `e29b47815bf3` (operator: *"i messaggi harness
hanno senso tutti o no?"*), both a SECOND TRUTH:

1. THE PLAN, PASTED AGAIN. `state_block` already re-shows the full task list
   every turn ("Harness state"), yet three messages repeated it: the `todo.write`
   acknowledgement ("Task list saved … OPEN (4): - n1 …") and both CONTINUE
   texts, which even said *"the full list is in 'Harness state'"* and then
   printed it. Five occurrences in one turn. (745944953f5f fixed the `todo.update`
   nudge; these are the same family.)
2. THE READ-BACK INVENTED A DELIVERABLE. The request was an audit meant for the
   CHAT and said *"do not write the deliverable"*; it also named two SOURCE
   files to read. `names_artifact` let `_TARGET_PATH` win unconditionally, so the
   harness ordered "Produce the file now" twice — against the request itself,
   and against the same turn's "Do NOT write files".

Contract:
  A `_next_open_line` names the FIRST open step (id, status, label), never a list
  B no harness text carries the `OPEN (N):` / "Open now:" list any more
  C `_close_todos_text` keeps the closure demand, names the next step, no list
  D a plain negation wins over a path named BEFORE it ("do not write the deliverable")
  E an OUTPUT named AFTER the negation still keeps the deliverable
  F the measured audit request produces no read-back at all

Deterministic and offline: `taskgraph.load` is stubbed; no model, no network.
Run: python3 tests/acceptance/bd40e9a7e1cb_harness_text_no_second_truth.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1702-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
for d in ("cfg", "data", "graphs"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A  # noqa: E402
from longrun.plan import artifacts as ART  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


NODES = [
    {"id": "n1", "status": "doing", "label": "probe the endpoint", "plan": 1},
    {"id": "n2", "status": "todo", "label": "write the report", "plan": 1},
    {"id": "n3", "status": "todo", "label": "ship the fix", "plan": 1},
    {"id": "n4", "status": "done", "label": "already finished", "plan": 1},
]

_orig_load = A.taskgraph.load


def _with_graph(nodes, fn):
    A.taskgraph.load = lambda _key=None: {"plan": 1, "nodes": list(nodes)}
    try:
        return fn()
    finally:
        A.taskgraph.load = _orig_load


sess = {"id": "v1702-sess", "messages": []}

# --- A: the one line names the first OPEN step, never the rest ----------------
line = _with_graph(NODES, lambda: A._next_open_line(sess))
check("A1 it names the first open step by id and status",
      "n1" in line and "[doing]" in line and "probe the endpoint" in line, line)
check("A2 it does NOT name the later steps",
      "n2" not in line and "n3" not in line and "write the report" not in line, line)
check("A3 it carries no list marker (no '  - n' / 'OPEN (' / 'Open now')",
      "  - n" not in line and "OPEN (" not in line and "Open now" not in line, line)
check("A4 a fully closed plan yields no line",
      _with_graph([{"id": "n1", "status": "done", "label": "x", "plan": 1}],
                  lambda: A._next_open_line(sess)) == "")

# --- B: the old list markers are gone from every harness text ----------------
_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
            encoding="utf-8").read()
check("B1 no harness text says 'Open now:' any more",
      _src.count("Open now:\\n") == 0, _src.count("Open now:\\n"))
check("B2 the todo.write ack points at the Harness state and the next step",
      "the full list is in your Harness state" in _src
      and "Task list saved (%d new step(s))" in _src)
check("B3 every plan nudge/continue is built from _next_open_line",
      _src.count("_next_open_line(sess)") >= 5, _src.count("_next_open_line(sess)"))
check("B4 only the two PIVOT texts still take the compact brief",
      _src.count("_open_todo_brief(sess)[1]") == 2,
      _src.count("_open_todo_brief(sess)[1]"))

# --- C: the closure demand survives, without the list -----------------------
close = _with_graph(NODES, lambda: A._close_todos_text(3, A._next_open_line(sess)))
check("C1 it still demands closing every step",
      "REJECTED" in close and "close every step" in close and "3 open step(s)" in close,
      close[:200])
check("C2 it points at the Harness state and names the next step",
      "The full list is in your Harness state." in close and "n1" in close, close[-260:])
check("C3 it does not re-paste the other steps", "n2" not in close and "n3" not in close)

# --- D/E/F: the read-back no longer invents a deliverable -------------------
_AUDIT = (
    "You are the COORDINATOR of a small team of agents.\n"
    "Aim: Deliverable: a 3-part audit pack from THREE workers.\n"
    "1) A43: report the exact line count of src/longrun/core/events.py (use shell.exec: wc -l).\n"
    "2) A44: report the exact number of top-level lines starting with 'def ' in "
    "src/longrun/util/dag.py (use grep).\n"
    "This turn is for planning only: inspect the workspace if useful, record your plan "
    "in your todos, then stop. Do not write the deliverable and do not execute the "
    "teammates' tasks yourself — the workers do the work and you synthesise their results."
)
check("D1 a negation wins over paths named to READ",
      ART.names_artifact(_AUDIT) is False, ART.names_artifact(_AUDIT))
check("D2 no read-back for the measured audit request",
      ART.nothing_written(_AUDIT, workspace=TMP, since=0.0) is None,
      ART.nothing_written(_AUDIT, workspace=TMP, since=0.0))
check("D3 the same request with a real output IS a deliverable",
      ART.names_artifact(_AUDIT.replace(
          "Do not write the deliverable and",
          "Write the result to out/report.md and")) is True)
check("E1 an output named AFTER the negation keeps the deliverable",
      ART.names_artifact("Do not write anything else; produce out/report.md.") is True)
check("E2 the measured request with a post-negation output IS a deliverable",
      ART.names_artifact(_AUDIT.replace(
          "Do not write the deliverable and",
          "Do not write the deliverable; produce out/report.md and")) is True)
check("F1 a negation about a DESTINATION still leaves the deliverable",
      ART.names_artifact("Create the CSV in out/ but do not write to /tmp.") is True)

print("---")
ok = sum(RESULTS)
print("%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
