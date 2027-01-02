#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a delegated worker turn is VISIBLE in the chat that launched it.) — pins wording/structure/call-shape in core, orchestrate; drift reddens it with the behaviour intact
"""3a5806236267 — a delegated worker turn is VISIBLE in the chat that launched it.

MEASURED (operator, 2026-12-12): after `dispatch` was retired (commit 6ae55602) every
delegation became a detached JOB, and a worker's turn runs on the WORKER's session.
Every frame it emitted carried `session=<worker>`, so a browser watching the LAUNCHING
chat saw a silent fan-out: minutes of tool work with no card. The old inline subagent
path had solved this by forwarding the child's frames to the parent's emitter with a
`subagent_id`, which the WebUI paints NESTED under its dispatch card.

Contract pinned here:
  A the bridge exists and is OPT-IN: `parent_bridge("")` returns None, so a manual
    turn keeps the old behaviour byte for byte;
  B it rewrites the frame onto the PARENT session, tags the worker identity and
    DROPS the worker's `turn_id` (the parent's channel would discard it otherwise);
  C it never draws a frame twice when the session is already the parent;
  D only the TOOL/AGENT (and the worker's TODO) frame kinds may cross:
    `graph.node.added`/`graph.node.updated` carry the plan itself, so the launching
    chat's Plan panel and task strip follow the worker's todos too; `chat.run`,
    `chat.done`, `chat.final`, `chat.stream.end` and `cost.*` belong to the WORKER's
    own turn state machine and copying one would close or re-open the LAUNCHING turn;
  E the whole chain is wired: `_run_agent` accepts `parent_event`, forwards it to
    `chat_stream_gen`, and the worker call site builds the bridge from the job's
    `assigned_by`;
  F a bridge failure can never break the worker turn (the publish is guarded).

Deterministic and offline: reads the shipped source and exercises `parent_bridge`
with a stubbed `publish`. No service, no model, no network.
Run: python3 tests/acceptance/3a5806236267_job_worker_frames_bridge_to_the_parent_chat.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


HTTP = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
JOBS = open(os.path.join(REPO, "src", "longrun", "orchestrate", "jobs.py"),
            encoding="utf-8").read()

check("E1 _run_agent accepts parent_event",
      re.search(r"def _run_agent\(self,[^)]*parent_event=None", JOBS, re.S) is not None)
check("E2 _run_agent forwards it to chat_stream_gen",
      "parent_event=parent_event" in JOBS)
check("E3 chat_stream_gen accepts it",
      re.search(r"def chat_stream_gen\([^)]*parent_event=None", HTTP, re.S) is not None)
check("E4 the worker call site builds the bridge from assigned_by",
      "assigned_by" in JOBS and "parent_bridge(" in JOBS)
check("E5 the worker call site passes it to _run_agent",
      re.search(r"_run_agent\(sid, cur[^)]*parent_event=_parent_ev", JOBS, re.S) is not None)

# D: the whitelist — the ONLY kinds allowed across.
m = re.search(r"_BRIDGED_KINDS = frozenset\(\((.*?)\)\)", HTTP, re.S)
block = m.group(1) if m else ""
check("D1 the bridged-kind whitelist exists", bool(block))
for kind in ("tool.call", "tool.result", "tool.output", "agent.thought"):
    check("D2 %s may cross" % kind, '"%s"' % kind in block)
# D2b: the worker's TODO frames cross too — otherwise the launching chat paints the
# todo CARDS but never the plan, and its Plan panel / task strip stay empty.
for kind in ("graph.node.added", "graph.node.updated"):
    check("D2b %s may cross" % kind, '"%s"' % kind in block)
for forbidden in ("chat.run", "chat.done", "chat.final", "chat.stream.end"):
    check("D3 %s is REFUSED" % forbidden, '"%s"' % forbidden not in block)
check("D4 cost.* is refused", '"cost.usage"' not in block)
check("D5 _emit consults the whitelist before forwarding",
      re.search(r"parent_event is not None and kind in _BRIDGED_KINDS", HTTP) is not None)

# F: a bridge failure cannot break the worker.
check("F1 the bridge publish is guarded",
      re.search(r"def parent_bridge.*?except Exception", HTTP, re.S) is not None)

# A/B/C: behaviour, with a stubbed publish.
import longrun.core.httpapi as H          # noqa: E402
captured = []
_orig = H.publish
H.publish = lambda kind, **d: captured.append((kind, d))
try:
    check("A1 an empty parent session disables the bridge", H.parent_bridge("") is None)
    check("A2 None disables it too", H.parent_bridge(None) is None)
    br = H.parent_bridge("PARENT1", agent="WORKER1", subjob="J1.1", job="J1")
    check("A3 a real parent returns a callable", callable(br))
    br("tool.call", {"session": "WORKER1", "turn_id": "T-worker", "tool": "fs.read"})
    check("B1 the frame lands once", len(captured) == 1, captured)
    if captured:
        k, d = captured[0]
        check("B2 the kind is unchanged", k == "tool.call", k)
        check("B3 the session is REWRITTEN to the parent", d.get("session") == "PARENT1", d.get("session"))
        check("B4 the worker session is kept as evidence", d.get("worker_session") == "WORKER1", d.get("worker_session"))
        check("B5 the worker turn_id is DROPPED", "turn_id" not in d, d.get("turn_id"))
        check("B6 the frame carries a subagent_id (the nesting key)", bool(d.get("subagent_id")), d.get("subagent_id"))
        check("B7 it is marked delegated", d.get("delegated") is True)
    captured.clear()
    br("tool.result", {"session": "PARENT1", "tool": "fs.read"})
    check("C1 a frame already on the parent is NOT drawn twice", captured == [], captured)
finally:
    H.publish = _orig

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
