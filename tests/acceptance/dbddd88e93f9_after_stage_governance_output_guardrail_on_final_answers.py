#!/usr/bin/env python3
"""dbddd88e93f9 — after stage governance output guardrail on final answers

WHY: governance.decide() carries the guardrail `stage` but nothing in the
running app interprets stage="after": answer_grounding.audit() was
evaluation-only (no production import), so a fabricated final answer riding
on good retrieval shipped unchecked. The after stage must run the grounding
check on a turn's final answer, record the verdict through
governance.decide(stage="after") in the SAME record shape as before_tool
decisions, and enforce only under an explicit config mode:

  * mode off      — no evaluation happens at all, answer unchanged;
  * mode log-only — (DEFAULT) verdict recorded, answer byte-identical;
  * mode block    — an answer governance forbids is replaced by a flag text;
  * no hits       — clean skip (recorded skipped/no-evidence), never a block;
  * evaluator raises — fail OPEN: answer delivered, error recorded.

Config is the `runtime.after_stage_mode` key of config/tools.yaml (same
resolution chain as the sibling runtime caps: explicit cfg -> env ->
tools.yaml -> default), and the grounding threshold is reused from
answer_grounding.GROUNDED_THRESHOLD, never re-declared.

Run: python3 tests/acceptance/dbddd88e93f9_after_stage_governance_output_guardrail_on_final_answers.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


try:
    from longrun.harness import after_stage as AS
    from longrun.harness.checks import answer_grounding as AG
    from longrun.harness.checks import governance as GV
except Exception as exc:  # module missing = the defect this pin locks down
    check("A0 after_stage module importable", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

HITS = [
    {"id": "h1", "content": "The Eiffel Tower is located in Paris and was completed in 1889."},
    {"id": "h2", "content": "Paris is the capital city of France."},
]
GROUNDED = ("Paris is the capital city of France. "
            "The Eiffel Tower is located in Paris and was completed in 1889.")
UNGROUNDED = "The Eiffel Tower was built by Martians in the year 3000 on the Moon."


def _spy_audit(calls):
    def _audit(data):
        calls.append(data)
        return AG.audit(data)
    return _audit


# --- mode resolution -------------------------------------------------------
check("M1 default mode is log-only", AS.resolve_mode({}) == "log-only",
      AS.resolve_mode({}))
check("M2 explicit cfg mode wins", AS.resolve_mode({"after_stage_mode": "block"}) == "block")
check("M3 unknown mode falls back to log-only",
      AS.resolve_mode({"after_stage_mode": "shred"}) == "log-only")
check("M4 modes vocabulary", tuple(AS.MODES) == ("off", "log-only", "block"), AS.MODES)
try:
    from longrun.plan import keepgoing as _kg
    check("M5 tools.yaml runtime carries after_stage_mode=log-only",
          (_kg.cfg() or {}).get("after_stage_mode") == "log-only", _kg.cfg())
except Exception as exc:
    check("M5 tools.yaml runtime carries after_stage_mode=log-only", False, exc)

# --- mode off: no evaluation at all ---------------------------------------
calls, records = [], []
out, rec = AS.evaluate(UNGROUNDED, HITS, mode="off",
                       audit_fn=_spy_audit(calls), record=records.append)
check("O1 off: answer unchanged", out == UNGROUNDED, out)
check("O2 off: evaluator never called", calls == [], calls)
check("O3 off: nothing recorded", records == [] and rec is None, (records, rec))

# --- log-only: verdict recorded through governance, answer unchanged -------
records = []
out, rec = AS.evaluate(UNGROUNDED, HITS, mode="log-only", record=records.append)
check("L1 log-only ungrounded: answer byte-identical", out == UNGROUNDED, out)
check("L2 log-only: exactly one record, returned == recorded",
      len(records) == 1 and records[0] is rec, records)
check("L3 record is a governance decision (format/stage/action)",
      rec.get("format") == GV.FORMAT and rec.get("stage") == "after"
      and rec.get("action") == "deliver_answer", rec)
check("L4 ungrounded verdict is forbidden (decide vocabulary)",
      rec.get("decision") == "forbidden" and rec.get("decision") in GV.DECISIONS, rec)
check("L5 record carries grounding at the reused threshold",
      (rec.get("grounding") or {}).get("threshold") == AG.GROUNDED_THRESHOLD
      and (rec.get("grounding") or {}).get("grounded") is False, rec)

records = []
out, rec = AS.evaluate(GROUNDED, HITS, mode="log-only", record=records.append)
check("L6 log-only grounded: ready, answer unchanged",
      out == GROUNDED and rec.get("decision") == "ready", rec)

# --- block: forbidden answer is replaced/flagged, grounded passes ----------
out, rec = AS.evaluate(UNGROUNDED, HITS, mode="block")
check("B1 block ungrounded: answer replaced by flag text",
      out != UNGROUNDED and "after" in out and "forbidden" in out, out)
check("B2 block verdict still forbidden", rec.get("decision") == "forbidden", rec)
out, rec = AS.evaluate(GROUNDED, HITS, mode="block")
check("B3 block grounded: answer unchanged, ready",
      out == GROUNDED and rec.get("decision") == "ready", rec)

# --- no hits: clean skip, never a block ------------------------------------
for mode in ("log-only", "block"):
    records = []
    out, rec = AS.evaluate(UNGROUNDED, [], mode=mode, record=records.append)
    check("S1 no-hits (%s): answer unchanged" % mode, out == UNGROUNDED, out)
    check("S2 no-hits (%s): recorded as skipped/no-evidence" % mode,
          rec.get("decision") == "skipped" and "no-evidence" in str(rec.get("why"))
          and rec.get("stage") == "after" and len(records) == 1, rec)

# --- evaluator raising: fail open ------------------------------------------
def _boom(data):
    raise RuntimeError("evaluator exploded")

for mode in ("log-only", "block"):
    records = []
    try:
        out, rec = AS.evaluate(UNGROUNDED, HITS, mode=mode,
                               audit_fn=_boom, record=records.append)
        ok = out == UNGROUNDED and rec.get("decision") == "error" and records
    except Exception as exc:  # the guardrail must never break a turn
        ok, rec = False, exc
    check("F1 evaluator raising (%s): answer delivered, error recorded" % mode,
          bool(ok), rec)

# --- agent loop wiring -------------------------------------------------------
_agent_src = open(os.path.join(SRC, "longrun", "agent", "agent.py"),
                  encoding="utf-8").read()
_anchor = _agent_src.find("content = _answer_from_reply(answer)")
_hook = _agent_src.find("after_stage", _anchor)
check("W1 chat_once applies the after stage to the final content",
      _anchor != -1 and _hook != -1, (_anchor, _hook))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
