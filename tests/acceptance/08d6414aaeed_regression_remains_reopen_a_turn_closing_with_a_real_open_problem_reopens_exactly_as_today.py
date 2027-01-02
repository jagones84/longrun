#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (REGRESSION: the REMAINS reopen mechanism is unchanged and works.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""08d6414aaeed — REGRESSION: the REMAINS reopen mechanism is unchanged and works.

Mandate 2027-01-01: the messenger is never the defect. REMAINS keeps reopening the
real problems it finds — untouched — and the class fix repairs the GENERATORS of
its recurring voices (a resumed close that re-scanned stale failures, a delivery
that lived as long as a process). This pin locks the reopen itself:

  A) a turn that closes with a REAL open problem still reopens ONE continuation
     turn through the same gate, with the same continuation mark and the same
     per-session round charge;
  B) the generator fix is surgical: a failure older than the turn's real `since`
     is NOT re-reported (the resumed-close path now passes that `since`).

Deterministic: temp data home, stubbed turn start, no model, no network.
Run: python3 tests/acceptance/08d6414aaeed_regression_remains_reopen_a_turn_closing_with_a_real_open_problem_reopens_exactly_as_today.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-remains-regress-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "DATA_DIR", "MESSAGES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import remains_loop as RL  # noqa: E402
from longrun.plan import remains_reconcile as RR  # noqa: E402
from longrun.core import httpapi as H  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


STARTED = []


def _fake_start(sid, message, sender=""):
    STARTED.append({"sid": sid, "message": message, "sender": sender})
    return {"ok": True, "turn_id": "T-remains-1"}


# --- A: the reopen mechanism works exactly as today -----------------------------
_orig_cfg = RL.config
_orig_start = H.start_session_turn
RL.config = lambda: {"enabled": True, "max_rounds": 3}
H.start_session_turn = _fake_start
try:
    sid = "sRemains"
    sess = {"id": sid, "messages": [
        {"role": "user", "content": "ship the exporter change"}]}
    answer = ("DONE\n**REMAINS**\n"
              "- the exporter still drops rows when a restart lands mid-export "
              "(unverified)\n")
    res = H.continue_remains_after_turn(
        sess, result={"role": "assistant", "content": answer},
        since=time.time() - 5.0)
    check("A1 a closing turn with a REAL open problem still reopens (continue=True)",
          res.get("continue") is True, res)
    check("A2 exactly ONE continuation turn was started, with the continuation mark",
          len(STARTED) == 1 and RL.CONTINUATION_PREFIX in STARTED[0]["message"]
          and STARTED[0]["sender"] == RL.CONTINUATION_SENDER, STARTED)
    check("A3 the round is charged on the session's chain (cap unchanged)",
          RL.rounds(sid) == 1, RL.rounds(sid))
    # A close that declares REMAINS nothing still stops the chain (no loop).
    _started_before = len(STARTED)
    res2 = H.continue_remains_after_turn(
        sess, result={"role": "assistant",
                      "content": "DONE\n**REMAINS** nothing\n"},
        since=time.time() - 5.0)
    check("A4 a close with REMAINS nothing reopens NOTHING (loop still converges)",
          res2.get("continue") is False and len(STARTED) == _started_before, res2)
finally:
    RL.config = _orig_cfg
    H.start_session_turn = _orig_start

# --- B: the generator fix is surgical (no stale failure re-report) --------------
now = time.time()
rows = [
    {"kind": "tool.result", "ts": now - 900.0,
     "data": {"tool": "shell.exec", "ok": False, "error": "stale failure from an old turn"}},
    {"kind": "tool.result", "ts": now - 1.0,
     "data": {"tool": "fs.edit", "ok": False, "error": "this turn's real failure"}},
]
old_and_new = RR.observed_failures(rows, since=now - 10.0)
check("B1 only THIS turn's failures are observed when the real since is passed",
      len(old_and_new) == 1 and "this turn" in old_and_new[0]["error"], old_and_new)
no_since = RR.observed_failures(rows)
check("B2 without since the old failure leaked in — the bug the fix closes",
      len(no_since) == 2, no_since)
with open(os.path.join(REPO, "src", "longrun", "core", "inflight.py"),
          encoding="utf-8") as f:
    _src = f.read()
_idx = _src.rindex("continue_remains_after_turn(")
_tail = _src[_idx:_idx + 300]
check("B3 the restart-resumed close passes the turn's real since",
      '**_call_kw' in _tail and '["since"] = _since' in _src, _tail[:200])

print("\n08d6414aaeed: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
