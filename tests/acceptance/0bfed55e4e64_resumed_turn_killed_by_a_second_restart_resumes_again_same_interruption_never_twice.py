#!/usr/bin/env python3
"""0bfed55e4e64 — resumed turn killed by a second restart resumes again, same interruption never twice

WHY: operator, 2026-12-13 17:09 screenshot: the harness-restart continuation
turn ran 2 steps, died on another restart, and never resumed again — a
terminal error and a blocked chat. The idempotence guard (2026-12-13) skips
resume delivery when the transcript carries `restart_continuation` meta or a
resume marker — but after a resumed turn RUNS, `begin()` refreshes the
inflight record's `ts`, so a SECOND kill is a NEW interruption whose marker
belongs to the old one. The marker skip must not fire then; the same-ts skip
still guarantees same-interruption-once.

Live self-check against `core/inflight.recover` (injectable load/active/
deliver — no server, no model): a resumed session with a NEWER record ts is
delivered again (and re-marked); the same record ts is skipped.
Run: python3 tests/acceptance/0bfed55e4e64_resumed_turn_killed_by_a_second_restart_resumes_again_same_interruption_never_twice.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import inflight  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _sess_with_marker():
    """A session whose tail carries a resume continuation (meta + text)."""
    return {
        "interrupted": {"at": 111.0},
        "messages": [
            {"role": "user", "content": "fix the bugs"},
            {"role": "assistant", "content": "working on it"},
            {"role": "user", "content": "[Harness restart] Service restarted cleanly.",
             "meta": {"restart_continuation": True}},
            {"role": "assistant", "content": "resumed, did 2 steps"},
        ],
    }


def _run_case(record_ts, map_ts):
    """One recover() run with a temp RESUMED map; returns the report."""
    tmp = tempfile.mkdtemp(prefix="inflight-")
    inflight.RESUMED = os.path.join(tmp, "inflight_resumed.json")
    inflight.INFLIGHT = os.path.join(tmp, "inflight_turns.json")
    if map_ts is not None:
        with io.open(inflight.RESUMED, "w", encoding="utf-8") as fh:
            fh.write('{"architect": %r}' % (map_ts,))
    with io.open(inflight.INFLIGHT, "w", encoding="utf-8") as fh:
        fh.write('{"architect": {"ts": %r, "pid": 1, "turn": 1}}' % (record_ts,))
    seen = []
    report = inflight.recover(
        load=lambda sid: _sess_with_marker(),
        active=lambda sid: False,
        deliver=lambda sid, text: seen.append((sid, text)) or {"ok": True},
        clear_after=False,
    )
    return report, seen


# Case 1: the resumed turn was killed by ANOTHER restart — a new record ts
# (begin() refreshed it) vs the recorded OLD ts. Must resume again.
rep, seen = _run_case(record_ts=200.0, map_ts=100.0)
check("A1 a new interruption of a resumed turn resumes again",
      rep.get("resumed") == ["architect"] and len(seen) == 1,
      detail=(rep.get("resumed"), rep.get("skipped")))
# ...and the map now records the NEW ts (so a third boot skips it).
_import_ok = True
try:
    import json as _json
    _m = _json.load(io.open(inflight.RESUMED, encoding="utf-8"))
    _import_ok = _m.get("architect") == 200.0
except Exception:
    _import_ok = False
check("A2 the new interruption is recorded as resumed", _import_ok)

# Case 2: the SAME interruption (record ts == recorded ts) must never deliver
# twice — the anti-loop property the guard was built for.
rep, seen = _run_case(record_ts=100.0, map_ts=100.0)
check("B1 the same interruption is never resumed twice",
      rep.get("resumed") == [] and len(seen) == 0
      and any(s["why"] == "already resumed for this interruption" for s in rep.get("skipped", [])),
      detail=(rep.get("resumed"), rep.get("skipped")))

# Case 3: legacy (no durable map entry yet) with a marker — still skipped,
# so a transcript-only anti-loop keeps working.
rep, seen = _run_case(record_ts=100.0, map_ts=None)
check("C1 a marked session with no map entry is still skipped",
      rep.get("resumed") == [] and len(seen) == 0,
      detail=(rep.get("resumed"), rep.get("skipped")))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
