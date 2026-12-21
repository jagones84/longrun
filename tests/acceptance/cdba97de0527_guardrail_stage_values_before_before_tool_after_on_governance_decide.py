#!/usr/bin/env python3
"""cdba97de0527 — guardrail stage values before before_tool after on governance decide

WHY: governance.decide() is longrun's before-tool-execution gate, but its
result carried no `stage`: measured on the base tree, every return dict in
src/longrun/harness/checks/governance.py lacks the key, so a caller cannot
tell a pre-LLM (`before`) guardrail or a post-LLM (`after`) guardrail from
the tool gate, and cannot round-trip the distinction.

The stage taxonomy is exactly ("before", "before_tool", "after"); the
existing tool-gating path defaults to "before_tool" so its verdicts are
unchanged. An invalid stage is rejected with ValueError at the boundary.

Run: python3 tests/acceptance/cdba97de0527_guardrail_stage_values_before_before_tool_after_on_governance_decide.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import governance as GV  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


ONT = {
    "read_file": {"effect": "read"},
    "write_file": {"requires": ["plan-approved"], "grants": ["file-written"]},
    "send_mail": {"requires": ["draft-reviewed"], "grant_required": "human-send"},
    "drop_all": {"forbids": ["audit-locked"]},
    "recoverable": ["draft-reviewed"],
    "protected": ["human-send"],
}

# Default: stage=before_tool, verdicts identical to the pre-stage fixtures
# (same cases as 4ee02a86b7c0 section 3).
ready = GV.decide({"action": "read_file"}, ONT, {"done": []})
check("default ready verdict unchanged", ready["decision"] == "ready", ready)
check("default stage is before_tool", ready.get("stage") == "before_tool", ready)
wait = GV.decide({"action": "send_mail"}, ONT, {"done": [], "grants": []})
check("default waiting verdict unchanged",
      wait["decision"] == "waiting" and wait["recoverable"]
      and wait.get("stage") == "before_tool", wait)
forbid = GV.decide({"action": "write_file"}, ONT, {"done": []})
check("default forbidden verdict unchanged",
      forbid["decision"] == "forbidden" and forbid.get("stage") == "before_tool", forbid)
locked = GV.decide({"action": "drop_all"}, ONT, {"done": [], "flags": ["audit-locked"]})
check("default forbidden-condition verdict unchanged",
      locked["decision"] == "forbidden" and locked.get("stage") == "before_tool", locked)
unknown = GV.decide({"action": "rm_rf"}, ONT, {"done": []})
check("default undeclared-action verdict unchanged",
      unknown["decision"] == "forbidden" and unknown.get("stage") == "before_tool", unknown)
granted = GV.decide({"action": "send_mail"}, ONT,
                    {"done": ["draft-reviewed"], "grants": ["human-send"]})
check("default granted verdict unchanged",
      granted["decision"] == "ready" and granted.get("stage") == "before_tool", granted)

# Explicit stage round-trips, verdict untouched, via kwarg and via the call record.
for stage in ("before", "after"):
    out = GV.decide({"action": "read_file"}, ONT, {"done": []}, stage=stage)
    check("explicit stage=%s round-trips" % stage,
          out.get("stage") == stage and out["decision"] == "ready", out)
    rec = GV.decide({"action": "read_file", "stage": stage}, ONT, {"done": []})
    check("call-record stage=%s round-trips" % stage,
          rec.get("stage") == stage and rec["decision"] == "ready", rec)
explicit_bt = GV.decide({"action": "read_file"}, ONT, {"done": []}, stage="before_tool")
check("explicit stage=before_tool round-trips",
      explicit_bt.get("stage") == "before_tool" and explicit_bt["decision"] == "ready",
      explicit_bt)
check("stage vocabulary is exactly before/before_tool/after",
      tuple(getattr(GV, "STAGES", ())) == ("before", "before_tool", "after"),
      getattr(GV, "STAGES", None))

# Invalid EXPLICIT stage is rejected at the boundary (ValueError), never
# silently defaulted. (Review finding 2026-12-21 re-pointed the record-carried
# case below: a stage carried in the call RECORD is data, not an explicit API
# call — the only production caller passes doc data uncaught, so an unknown
# record stage must be ignored, not crash the decision.)
for bad_call in (
        lambda: GV.decide({"action": "read_file"}, ONT, {"done": []}, stage="during"),
        lambda: GV.decide({"action": "read_file"}, ONT, {"done": []}, stage="")):
    try:
        bad_call()
        check("invalid explicit stage rejected", False, "no ValueError raised")
    except ValueError:
        check("invalid explicit stage rejected", True)

# Record-carried unknown stage: ignored, falls back to DEFAULT_STAGE, no crash.
legacy = GV.decide({"action": "read_file", "stage": "chat"}, ONT, {"done": []})
check("record-carried stage='chat' ignored -> default stage, no crash",
      legacy.get("stage") == "before_tool" and legacy["decision"] == "ready", legacy)

# Grant-required return path carries the stage (previously untested branch):
# obligations met, but the required grant is not held -> forbidden + stage.
grant_blocked = GV.decide({"action": "send_mail"}, ONT,
                          {"done": ["draft-reviewed"], "grants": []}, stage="after")
check("grant-required path is forbidden and carries the stage",
      grant_blocked["decision"] == "forbidden"
      and grant_blocked.get("stage") == "after"
      and grant_blocked.get("missing") == ["human-send"], grant_blocked)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
