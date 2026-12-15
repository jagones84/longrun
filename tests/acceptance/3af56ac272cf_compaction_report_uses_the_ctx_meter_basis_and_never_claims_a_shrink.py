#!/usr/bin/env python3
"""3af56ac272cf — the compaction report speaks the ctx METER's basis, and never claims a shrink it did not do.

Measured (2026-12-10, session `Git_merger`): the rail measured `ctx 66%
(173854 tok)` while the compaction card of the SAME session said
`114029 -> 8659 tokens`. Two numbers for one event, on two bases:
`stats["input_tokens"]` is the transcript ALONE (`_msgs_tokens(messages)`),
while the meter counts the EFFECTIVE prompt (`system_engine` + transcript +
pending turn, `httpapi.context_usage`). The system prompt here is ~60k tokens,
so the operator read a 114k fold where 173k had been sent, and could not
reconcile the card with the bar right above it.

Contract:
  A) the compaction's before/after pair is the EFFECTIVE prompt (system prompt
     + transcript), i.e. the SAME basis as `context_usage`;
  B) the marker, the `sess["compaction"]` record and `stats` all carry that ONE
     pair;
  C) when the fold does NOT shrink the prompt (a tiny session whose extractive
     summary is longer than what it replaced) the marker/record SAY SO instead
     of printing a reduction that never happened.

Deterministic: temp stores, no model, no network.
Run: python3 tests/acceptance/3af56ac272cf_compaction_report_uses_the_ctx_meter_basis_and_never_claims_a_shrink.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-cmpbasis-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401 — import order (agent cycle)
from longrun.core import httpapi  # noqa: E402
from longrun.model import context_engine  # noqa: E402
from longrun.model import rllm  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail else ""))


# No model: the summarizer returns None -> the engine's extractive merge runs.
_orig = httpapi._summarize_with_llm
httpapi._summarize_with_llm = (lambda messages, model=None, session=None, meta=None,
                               cancel=None: None)


def _seed(sid, pairs):
    sess = server.get_or_create_session(sid)
    for role, text in pairs:
        server.append_message(sess, role, text)
    return server.load_session(sid)


rllm.set_policy_override(keep_recent_min_tokens=0)
try:
    # ---- A/B: a real fold, reported on the meter's basis -------------------
    SID = "cmpbasis01"
    pairs = []
    for i in range(12):
        pairs.append(("user", "u%d %s" % (i, "x" * 240)))
        pairs.append(("assistant", "a%d %s" % (i, "y" * 240)))
    sess = _seed(SID, pairs)
    sysp_before = context_engine.count_tokens(httpapi.chat_system_prompt(sess))
    # The meter ALSO counts the per-turn injection the user message carries (the
    # persistent task list + the memory index, `user_turn_context`). The report
    # must use the same block, or the two numbers drift by exactly its size.
    extra_before = context_engine.count_tokens(
        httpapi.user_turn_context(session_id=SID, sess=sess,
                                  history=sess.get("messages") or []) or "")
    meter_before = httpapi.context_usage(SID)
    stats = server.compact_session(SID, origin="manual")
    after = server.load_session(SID)
    rec = after.get("compaction") or {}

    check("A0 the fold happened", int(stats.get("compacted") or 0) > 0, stats.get("compacted"))
    # The per-turn block is LIVE (the task list it renders moves between two
    # reads of the same session), so the exact-sum contract is asserted with a
    # tolerance on that one component, never on the transcript or the system
    # prompt: measured 1039 vs 1036 tokens across the two reads.
    _exp_before = sysp_before + extra_before + int(stats.get("input_tokens") or 0)
    _got_before = int(stats.get("prompt_tokens_before") or 0)
    check("A1 the reported 'before' is the EFFECTIVE prompt (system + turn context + transcript)",
          abs(_got_before - _exp_before) <= max(64, int(_exp_before * 0.01))
          and int(stats.get("tokens_before") or 0) == _got_before,
          "prompt_before=%s expected=%s sysp=%s turnctx=%s input_tokens=%s"
          % (_got_before, _exp_before,
             sysp_before, extra_before, stats.get("input_tokens")))
    check("A2 it is strictly larger than the transcript alone (the system prompt is counted)",
          int(stats.get("tokens_before") or 0) > int(stats.get("input_tokens") or 0),
          "%s vs %s" % (stats.get("tokens_before"), stats.get("input_tokens")))
    # The ONE contract that killed the incident: the card and the bar agree.
    _used = int(meter_before.get("tokens_used") or 0)
    _tol = max(64, int(_used * 0.02))
    check("A3 the 'before' agrees with the ctx meter that sits above it",
          abs(_used - int(stats.get("prompt_tokens_before") or 0)) <= _tol,
          "meter=%s report=%s tol=%s" % (_used, stats.get("prompt_tokens_before"), _tol))
    check("A4 the 'after' carries the SAME basis (the pair shifts by the transcript delta)",
          int(stats.get("prompt_tokens_after") or 0) - int(stats.get("prompt_tokens_before") or 0)
          == int(stats.get("tokens_after") or 0) - int(stats.get("input_tokens") or 0),
          "%s -> %s (transcript %s -> %s)"
          % (stats.get("prompt_tokens_before"), stats.get("prompt_tokens_after"),
             stats.get("input_tokens"), stats.get("tokens_after")))
    check("A5 the durable record carries that one pair",
          int(rec.get("tokens_before") or 0) == int(stats.get("prompt_tokens_before") or 0)
          and int(rec.get("tokens_after") or 0) == int(stats.get("prompt_tokens_after") or 0),
          rec)
    _mk = str(stats.get("marker") or "")
    check("A6 the marker names the SAME pair (no per-surface re-format)",
          httpapi._short_tokens(stats.get("prompt_tokens_before")) in _mk
          and httpapi._short_tokens(stats.get("prompt_tokens_after")) in _mk,
          _mk[:160])
    check("A7 a real fold is reported as one",
          rec.get("shrank") is True and "did not shrink" not in _mk,
          (rec.get("shrank"), _mk[:120]))

    # ---- C: a fold that does NOT shrink must say so -------------------------
    SID2 = "cmpbasis02"
    _seed(SID2, [("user", "u0"), ("assistant", "a0"), ("user", "u1")])
    stats2 = server.compact_session(SID2, origin="manual")
    rec2 = (server.load_session(SID2).get("compaction") or {})
    _mk2 = str(stats2.get("marker") or "")
    check("C0 the case is real: the extractive summary GREW the prompt",
          int(stats2.get("prompt_tokens_after") or 0)
          >= int(stats2.get("prompt_tokens_before") or 0),
          "%s -> %s" % (stats2.get("prompt_tokens_before"),
                         stats2.get("prompt_tokens_after")))
    check("C1 the record does not pretend it shrank",
          rec2.get("shrank") is False, rec2)
    check("C2 the marker says the prompt did not shrink",
          "did not shrink" in _mk2, _mk2[:200])
finally:
    rllm.clear_policy_override()
    httpapi._summarize_with_llm = _orig

print("---")
ok = sum(results)
print("3af56ac272cf: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
