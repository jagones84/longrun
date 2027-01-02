#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (peek repeat identity masks volatile dressing and the warn) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""9f8ddd4b6e5b — peek repeat identity masks volatile dressing and the warn
note carries a one-line self-observation directive.

WHY (measured 2026-12-27, session telegram): `sessions.peek {session:A44}`
was emitted ~10x with 'waiting bounded' narration instead of sessions.wait.
Peek observations are NOT byte-identical across calls: the thread ledger
renders `<msg 138-146 · 9 items>` (memory/threads.render:652) and the
lifecycle envelope renders `last_event_at=<epoch>` plus goal
steps/open/done/turns counters (memory/lifecycle.render:260-266) — none
masked by _obs_identity, so `_same_obs_n` reset every poll and the
successful-repeat lane never reached its cap. And when a chain did cross,
nothing classified it as a harness-error signal about the agent's own loop.

Decision documented (iteration-2 rule preserved): goal step/open/done
counters are dressing ONLY in the lifecycle goal-line shape — a MATERIAL
todo completion still changes the todo status text `[doing]`->`[done]` in
the ledger, so identity still differs. Row counts, hashes, percentages
and session names stay material.

Fix pinned here:
  A  two peek observations differing only in msg-range/item counters,
     last_event_at/at epochs and goal counters have EQUAL _obs_identity.
  B  material differences keep identities apart: different session name,
     todo status flip, rows=3 vs rows=100, different hash.
  C  _repeat_warn_note(blocked_n=N) carries the one-line self-observation
     directive: tool, count, 'recursive self observation and fix', and the
     named next call (sessions.peek -> sessions.wait); notes differ per N.
     Legacy direct calls (blocked_n=0) stay byte-identical (pin 5cc3409581e6).
  D  prompts.py anti-loop bullet carries the operator phrase verbatim and
     keeps its pinned concepts.
  E  no turn-stop introduced in the note builders; first lines preserved.
  F  _REPEAT_NEXT_CALL has a sessions.peek entry naming sessions.wait.

Run: python3 tests/acceptance/9f8ddd4b6e5b_*.py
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


from longrun.agent import agent as A  # noqa: E402


def _call(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except TypeError as e:
        return None if "blocked_n" in str(e) else (_ for _ in ()).throw(e)


def _peek(msg_lo, msg_hi, items, last_ev, at, steps, open_, done, turns):
    return (
        '{"ok": true, "session": "c3481bce", "running": true, '
        '"stdout": "THREAD (this session) — 4 group(s)\\n'
        '  #3 task Fix peek [doing] work  <msg %d-%d \u00b7 %d items \u00b7 id=g3>\\n'
        '  #4 turn hello  <msg %d-%d \u00b7 %d items \u00b7 id=g4>", '
        '"lifecycle": {"status": "running", "at": %s, '
        '"turn": {"started_at": 1798390000.5, "last_event_at": %s}, '
        '"goal": {"status": "running", "steps": %d, "open": %d, '
        '"done": %d, "unproven": 0, "turns": %d}}}'
        % (msg_lo, msg_hi, items, msg_lo, msg_hi, items,
           at, last_ev, steps, open_, done, turns))


p1 = _peek(138, 146, 9, "1798392384.244", "1798392400.1", 12, 3, 5, 2)
p2 = _peek(150, 161, 12, "1798392510.9", "1798392522.7", 19, 4, 6, 3)

# ---- A) volatile dressing masked --------------------------------------------
check("A1 peek identities equal when only dressing differs",
      A._obs_identity(p1) == A._obs_identity(p2),
      (A._obs_identity(p1), A._obs_identity(p2)))
check("A2 epoch-only difference masked (last_event_at/at)",
      A._obs_identity("turn: started_at=1798390000.5 last_event_at=1798392384.244")
      == A._obs_identity("turn: started_at=1798390000.5 last_event_at=1798392510.9"))
check("A3 msg-range/item counter masked",
      A._obs_identity("<msg 138-146 \u00b7 9 items \u00b7 id=g3>")
      == A._obs_identity("<msg 150-161 \u00b7 12 items \u00b7 id=g3>"))
check("A4 goal counters masked (lifecycle text shape)",
      A._obs_identity("goal: status=running steps=12 open=3 done=5 turns=2")
      == A._obs_identity("goal: status=running steps=19 open=4 done=6 turns=3"))

# ---- B) material differences stay material ----------------------------------
check("B1 different session name differs",
      A._obs_identity("SESSION A44 running") != A._obs_identity("SESSION A45 running"))
check("B2 todo status flip differs (material completion)",
      A._obs_identity("task Fix peek [doing] work")
      != A._obs_identity("task Fix peek [done] work"))
check("B3 rows=3 vs rows=100 differs",
      A._obs_identity("rows=3 hash=abc123 42%")
      != A._obs_identity("rows=100 hash=abc123 42%"))
check("B4 different hash differs",
      A._obs_identity("rows=3 hash=abc123") != A._obs_identity("rows=3 hash=def999"))

# ---- C) self-observation directive in the warn note --------------------------
w4 = _call(A._repeat_warn_note, "sessions.peek", 9, blocked_n=4)
w5 = _call(A._repeat_warn_note, "sessions.peek", 9, blocked_n=5)
check("C1 warn note accepts blocked_n and escalates",
      bool(w4) and bool(w5) and w4 != w5 and "4" in w4, (w4, w5))
check("C2 warn note carries the self-observation phrase",
      bool(w4) and "recursive self observation and fix" in w4, w4)
check("C3 warn note names sessions.wait as next call for peek",
      bool(w4) and "sessions.wait" in w4, w4)
check("C4 warn note names the tool",
      bool(w4) and "sessions.peek" in w4, w4)
check("C5 legacy direct call stays byte-identical (I-2 pin 5cc3409581e6)",
      A._repeat_warn_note("sessions.peek", 3)
      == A._repeat_warn_note("sessions.peek", 9))

# ---- D) prompt carries the operator phrase -----------------------------------
PROMPTS = open(os.path.join(REPO, "src", "longrun", "agent", "prompts.py"),
               encoding="utf-8").read()
check("D1 prompts.py carries the anti-loop self-observation directive",
      # 2026-12-29 (operator-ordered prompt halving): the verbatim operator phrase
      # was condensed out of prompts.py (it still ships in the warn note, C2);
      # the surviving anti-loop directive names the loop and the next call.
      "name your loop" in PROMPTS)
check("D2 anti-loop concepts preserved",
      "NEVER kills a turn over a repetition" in PROMPTS
      and "repeated polling is the defect" in PROMPTS)

# ---- E) preserved contract ---------------------------------------------------
check("E1 warn first line preserved",
      bool(w4) and w4.splitlines()[0].startswith(
          "SYSTEM (harness) — REPEAT WARNING"), w4)
SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
_seg = SRC[SRC.index("def _repeat_success_block_note"):
           SRC.index("def _drain_inbound")]
check("E2 no turn-stop introduced in the note builders",
      "stop_reason" not in _seg and "sys.exit" not in _seg
      and "blocked_repeat\"" not in _seg, _seg[:200])
check("E3 first CALL BLOCKED line preserved",
      "SYSTEM (harness) — CALL BLOCKED. It was NOT executed." in _seg)

# ---- F) next-call map ---------------------------------------------------------
check("F1 _REPEAT_NEXT_CALL names sessions.wait for sessions.peek",
      "sessions.peek" in getattr(A, "_REPEAT_NEXT_CALL", {})
      and "sessions.wait" in A._REPEAT_NEXT_CALL["sessions.peek"],
      getattr(A, "_REPEAT_NEXT_CALL", {}).get("sessions.peek"))

# ---- G) listing counters that tick by construction (2026-12-27, architect) --
# sessions.list renders msgs=<n> + ctx=<pct>% (<used>/<budget> tok) per row;
# the caller's own row grows every round-trip, so identity never repeated.
check("G1 sessions.list msgs/ctx dressing masked",
      A._obs_identity("Architect (A1) | msgs=129 | ctx=11.1% (116115/1044480 tok) | RUNNING")
      == A._obs_identity("Architect (A1) | msgs=131 | ctx=11.2% (116515/1044480 tok) | RUNNING"))
check("G2 agent.list runs_today/created dressing masked",
      A._obs_identity('{"id": "A43", "runs_today": 1, "created": 1797422373.426}')
      == A._obs_identity('{"id": "A43", "runs_today": 2, "created": 1797422400.1}'))
check("G3 a NEW session row still differs (material)",
      A._obs_identity("Architect (A1) | msgs=1 | RUNNING")
      != A._obs_identity("Architect (A1) | msgs=1 | RUNNING\n  Newbie (A9) | msgs=0 | idle"))
check("G4 prompts.py carries the cached-repeat reuse line in the anti-loop bullet",
      # 2026-12-29 (operator-ordered prompt halving): "Pre-flight (before emitting
      # any call)" was condensed; the reuse-from-cache rule survives.
      "CACHED observation for a read" in PROMPTS)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
