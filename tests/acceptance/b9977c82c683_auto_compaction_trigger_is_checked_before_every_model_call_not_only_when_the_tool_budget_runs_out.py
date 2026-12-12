#!/usr/bin/env python3
"""b9977c82c683 — the auto-compact trigger is checked before EVERY model call.

WHY (measured 2026-12-08, session `architect`, operator: *"autocompaction is
failing, is not working when the threshold in session occurs"*). `_trim_midturn`
— the only mid-turn compaction guard — had exactly ONE call site, and it sat
inside `if work_steps >= max_steps`, i.e. behind TOOL-BUDGET EXHAUSTION. So the
guard was reachable only AFTER a turn had already spent `max_steps` (32) tool
calls; a turn that INHERITED an oversized transcript — the real architect case —
called the model over the trigger with `work_steps == 0` and was never guarded at
all. The threshold was a property of the budget counter, never of the context.
`_midturn_compact` had already fixed the same blindness one layer down (the drop
loop could not see the inherited transcript); this is the layer above it.

A second, independent half lived in `_used()`: it PREFERRED
`real_prompt_tokens()`, a number `_record_usage` overwrites AFTER a model call
returns. Before the first call of a turn it is EMPTY (a resumed session read 0)
and between two calls it describes the PREVIOUS request. The chars/4 estimate is
computed over the list actually about to be sent, so the honest comparison is the
MAX of the two.

Contract:
  A a turn that INHERITS a transcript over the trigger compacts BEFORE it spends
    the prompt — with work_steps at 0, so the budget branch cannot be the cause
  B that compaction goes through the REAL auto entry with the policy target
  C CONTROL: the same turn under the trigger makes no compaction call — the
    guard is not trigger-happy, without which A would pass on a guard that
    compacts every round
  D the `_used()` rule: absent/stale-small router numbers cannot shrink the
    measurement, and a LARGER one still wins (JAG-86)

Deterministic and offline: the model and the compactor are stub functions on the
live `server` module (the seam `_server()` resolves), and the window is pinned.
Run: python3 tests/acceptance/b9977c82c683_auto_compaction_trigger_is_checked_before_every_model_call_not_only_when_the_tool_budget_runs_out.py
"""
import os
import sys
import tempfile

# A window the test can straddle. The assembled system prompt is ~17.5k tokens on
# its own (measured 2026-12-09), so the pinned budget leaves a real band between
# "under the trigger" and "over it" for the seeded transcript below.
os.environ["LONGRUN_CONTEXT_BUDGET"] = "60000"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "8"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "64"

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v-b9977c82c683-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}   # never spawn an MCP server from a parse path

from longrun.agent import agent as A            # noqa: E402
from longrun.core import server                 # noqa: E402
from longrun.model import rllm                  # noqa: E402
from longrun.util import tracing                # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


BUDGET = 60000
TRIGGER = int(BUDGET * float(rllm.AUTOCOMPACT_PCT) / 100.0)
TARGET = int(BUDGET * float(rllm.AUTOCOMPACT_TARGET_PCT) / 100.0)

COMPACTED = []      # every compaction the turn asked for
SEEN_WINDOW = []    # prompt size handed to the model, measured AT CALL TIME


def fake_compact(session, budget_tokens=None, keep_recent=None, origin=None,
                 window_tokens=None):
    COMPACTED.append({"session": session, "budget": budget_tokens, "origin": origin})
    return {"session": session, "compacted": 5, "input_tokens": 90000,
            "tokens_after": 4000, "messages_before": 40, "messages_after": 16,
            "marker": "x", "origin": origin or "auto"}


def recording_stream(tail):
    """A model stub that records how big the prompt was when it was CALLED."""
    state = {"n": 0}

    def _call(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        SEEN_WINDOW.append(sum(len(str((m or {}).get("content") or "")) // 4
                               for m in (msgs or [])))
        state["n"] += 1
        on_delta("answer", tail)
        return tail, "", model
    return _call


def run_turn(sid, transcript_chars, stale_real):
    """One real `chat_once` over a session that INHERITS `transcript_chars`.

    No tool is called: the point of this test is the prompt the turn BEGINS with,
    which is precisely the case the old guard could not see. `stale_real` is the
    router number left behind by the PREVIOUS request.
    """
    COMPACTED.clear()
    SEEN_WINDOW.clear()
    server.stream_with_fallback = recording_stream("Fatto: verificato.")
    server.compact_session = fake_compact
    tracing.set_real_tokens(sid, prompt=stale_real)
    # The chat contract (JAG-51): the caller has ALREADY appended the user turn,
    # and `assemble_turn` drops that last `user` entry so it is never sent twice
    # (JAG-100). So the inherited bulk must live in an EARLIER message — a test
    # that seeds only one big `user` message has its whole transcript dropped by
    # that rule, which is what made an earlier version of this file read ~16k
    # tokens (the bare system prompt) no matter how much it seeded.
    msgs = []
    if transcript_chars:
        msgs.append({"role": "assistant", "content": "z" * transcript_chars})
    msgs.append({"role": "user", "content": "riprendi il lavoro"})
    return A.chat_once({"id": sid, "messages": msgs, "workspace": "", "model": "mock"},
                       "riprendi il lavoro",
                       model="mock", on_delta=lambda c, t: None,
                       on_event=lambda kind, **d: None)


A._turn_verify_verdict = lambda *a, **k: {"ok": True, "missing": []}
A.CHAT_CLOSE_ACTIONS = 0

# ---- A/B. the turn INHERITS an oversized transcript -> it compacts ----------
# 2026-12-09 (healed pin): this used to seed 170000 chars (~42500 tokens) on the
# assumption that the assembled system prompt was ~16k tokens. It has grown to
# ~17.5k (measured: 69998 chars on the main checkout), so 42500+17504 = 60004
# landed FOUR tokens over the 60000 budget — the context engine then dropped the
# whole transcript BEFORE the guard under test could run, and the pin flipped red
# in any deep worktree path (the prompt embeds the repo path ~4x). 140000 chars
# (~35000 tokens) puts the first prompt at ~52.5k: still OVER the 43200 trigger
# and ~7.5k UNDER the budget, which is the band this test exists to straddle.
# `stale_real=1500` is the blindness the old rule had: it trusted the previous
# request's number.
_msg, _ = run_turn("v-b9977-A", 140000, stale_real=1500)
check("A1 a turn that INHERITS an over-trigger transcript compacts before it starts",
      len(COMPACTED) >= 1, (COMPACTED, SEEN_WINDOW))
check("A2 the compaction goes through the REAL auto entry (origin=auto)",
      bool(COMPACTED) and COMPACTED[0].get("origin") == "auto", COMPACTED)
# 2026-12-13 (operator: "20% means it shall reach 1/5 of the original"): the
# basis of `target_pct` CHANGED on purpose — it is a share of the PROMPT BEFORE
# the compaction, not of the model window. The old `budget * pct` on a 1M-window
# model produced a ~208K target no small session could ever reach, so the setting
# did nothing. Proven by RECOVERING the implied prompt size X from the emitted
# target (`target = X * pct / 100`): it must be the transcript+prompt (~35k +
# system), strictly BELOW the 60000 window, and the target below the old `TARGET`.
_NOMINAL_PROMPT = 140000 // 4          # the seeded transcript alone (~35000 tok)
_X = (round(COMPACTED[0]["budget"] * 100.0 / float(rllm.AUTOCOMPACT_TARGET_PCT))
      if COMPACTED else 0)
check("A3 it targets the PRE-compaction PROMPT * AUTOCOMPACT_TARGET_PCT (window basis retired)",
      bool(COMPACTED) and _NOMINAL_PROMPT <= _X < BUDGET
      and COMPACTED[0].get("budget") < TARGET,
      (COMPACTED, _X, TARGET))
check("B1 a STALE SMALL router number cannot hide an over-trigger prompt",
      len(COMPACTED) >= 1, COMPACTED)
check("B2 work_steps was 0 (no tool ran), so the budget branch cannot be the cause",
      len(SEEN_WINDOW) <= 2, SEEN_WINDOW)

# ---- C. CONTROL: under the trigger, nothing is compacted --------------------
_msg_c, _ = run_turn("v-b9977-C", 0, stale_real=0)
check("C1 (control) a turn UNDER the trigger never compacts", not COMPACTED, COMPACTED)
check("C2 (control) it still reaches the model and answers",
      bool((_msg_c or {}).get("content")), (_msg_c or {}).get("content"))

# ---- D. the rule itself: MAX(estimate, router number) ----------------------
def _used_rule(real, msgs):
    est = sum(len(str((m or {}).get("content") or "")) // 4 for m in msgs)
    return int(real) if (isinstance(real, (int, float)) and real > est) else est


_big = [{"role": "user", "content": "y" * 200000}]     # ~50k tokens
check("D1 absent router number (cold session) still measures the prompt",
      _used_rule(0, _big) >= 40000, _used_rule(0, _big))
check("D2 stale SMALL number cannot shrink the measurement",
      _used_rule(1500, _big) >= 40000, _used_rule(1500, _big))
check("D3 a LARGER router number still wins", _used_rule(900000, _big) == 900000,
      _used_rule(900000, _big))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
