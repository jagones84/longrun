#!/usr/bin/env python3
"""1b529cc3fab7 — run journal reconstruction and timeline reader

WHY (operator, 2026-12-28): an agent calls tools, delegates to other agents and
does a lot of work; ONE file must let any agent rebuild the whole run instant by
instant — turns, tool calls with their inputs/outputs, delegations, and every
warning/error/tool failure — with no confusion, for debug and automatic
bug-finding. The durable timeline used to be SPLIT across stores and the one
carrying it (`data/events.db`) is PRUNED (JAG-300), so no ONE file reconstructed
a run. This pins the fix: the per-session run journal is written at the single
`events.publish` choke point, routes run-named tool events to their session,
drops streaming frames, marks failures, and the `timeline` reader surfaces it all
plus the files it points at.

Run: python3 tests/acceptance/1b529cc3fab7_run_journal_reconstruction_and_timeline_reader.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


SID = "journaltest01"


def main():
    from longrun.core import events
    from longrun.util import runjournal as rj
    from longrun.tools import diag

    # 1. A run opens: `run.start` carries BOTH run and session -> journal created,
    #    and the run->session binding is learned for the events that follow.
    events.publish("run.start", run="runAAA", session=SID, run_kind="chat")
    path = rj.journal_path(SID)
    check("journal file created at <sessions>/<sid>.journal.jsonl",
          bool(path) and os.path.exists(path), path)

    # 2. Streaming frames are NOT the spine: they must never be written.
    events.publish("chat.delta", session=SID, text="hello")
    events.publish("tool.output", run="runAAA", tool="shell", line="x")

    # 3. A run-named tool event with NO session still reaches the session's
    #    journal (filled from the run.start binding) — turns, inputs, results.
    events.publish("tool.call", run="runAAA", tool="shell", args={"cmd": "ls -la"})
    events.publish("tool.result", run="runAAA", tool="shell", ok=False,
                   error="command not found")
    # 4. A delegation is a first-class row.
    events.publish("subagent.spawned", session=SID, run_id="childBB",
                   subagent_id="sub_1", goal="investigate the failing build")
    events.publish("chat.done", session=SID, status="done")

    recs = rj.read(SID)
    kinds = [r["kind"] for r in recs]
    check("run.start is journaled", "run.start" in kinds, kinds)
    check("chat.delta is NOT journaled", "chat.delta" not in kinds, kinds)
    check("tool.output is NOT journaled", "tool.output" not in kinds, kinds)
    check("run-named tool.call routed to the session journal",
          "tool.call" in kinds, kinds)
    check("tool.call BEFORE tool.result (chronological)", 
          kinds.index("tool.call") < kinds.index("tool.result"), kinds)
    check("subagent.spawned journaled", "subagent.spawned" in kinds, kinds)
    # Ordering is by timestamp: run.start was published first.
    check("run.start is the first record", kinds and kinds[0] == "run.start", kinds)

    # 5. A failed tool result is an ERROR the reader can filter to.
    errs = rj.errors(SID)
    check("failed tool.result carries severity=error",
          any(r["kind"] == "tool.result" and r["sev"] == "error" for r in errs),
          [(r["kind"], r["sev"]) for r in recs])

    # 6. severity_of is the ONE classifier (payload wins, then kind, then facts).
    check("severity_of honours a kind class",
          rj.severity_of("turn.failure", {}) == "error")
    check("severity_of reads a payload severity",
          rj.severity_of("settings.diagnostic", {"severity": "warning"}) == "warning")
    check("severity_of: ok=false tool.result is an error",
          rj.severity_of("tool.result", {"ok": False}) == "error")
    check("severity_of: a normal event is info",
          rj.severity_of("tool.call", {}) == "info")

    # 7. The reader reconstructs the session and NAMES the files it points at.
    rep = diag.timeline(SID)
    check("timeline ok + session echoed", rep.get("ok") and rep.get("session") == SID, rep)
    check("timeline counts the run.start", "run.start" in rep.get("by_kind", {}), rep.get("by_kind"))
    check("timeline flags >=1 error", rep.get("errors", 0) >= 1, rep.get("errors"))
    check("timeline lists the delegation",
          any(d.get("run_id") == "childBB" for d in rep.get("delegations", [])),
          rep.get("delegations"))
    check("timeline names the journal file it read",
          rep.get("journal_file") == path, rep.get("journal_file"))
    check("timeline names the message log (full tool bodies) it points at",
          bool(rep.get("message_log_file")), rep.get("message_log_file"))
    check("timeline problems hold the tool failure",
          any(e["kind"] == "tool.result" for e in rep.get("problems", [])),
          [e["kind"] for e in rep.get("problems", [])])

    # 8. A missing session is refused, never a crash.
    check("timeline refuses an empty session",
          diag.timeline("").get("ok") is False)

    # 9. The reader is REACHABLE through the agent-facing CONTRACT — not only the
    #    handler. Defect found and fixed 2026-12-28: `self_tool` handled `timeline`
    #    but `self.timeline` was absent from the action enum and `_SUBTOOL_FIELDS`,
    #    so `_build_canonical_schemas` never built it and NO agent could call it
    #    (the handler-only test above stayed green while the surface was sealed).
    from longrun.tools import registry as R
    _enum = ((R.LEGACY_SCHEMAS["self"]["properties"].get("action") or {})
             .get("enum") or [])
    check("self.timeline is in the action enum", "timeline" in _enum, _enum)
    check("self has a _SUBTOOL_FIELDS row for timeline",
          "timeline" in R._SUBTOOL_FIELDS.get("self", {}),
          R._SUBTOOL_FIELDS.get("self", {}))
    _canon = R._build_canonical_schemas()
    check("self.timeline is a canonical schema", "self.timeline" in _canon,
          [k for k in _canon if k.startswith("self.")])
    check("self.timeline declares session/limit/errors_only/kind",
          {"session", "limit", "errors_only", "kind"}
          <= set((_canon.get("self.timeline") or {}).get("properties") or {}),
          sorted((_canon.get("self.timeline") or {}).get("properties") or {}))
    check("self.timeline has guidance",
          "self.timeline" in R._SUBTOOL_GUIDANCE)
    check("self.timeline is a plan read-only tool",
          "self.timeline" in R.PLAN_READ_ONLY_TOOLS)

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(0 if all(RESULTS) else 1)


if __name__ == "__main__":
    main()
