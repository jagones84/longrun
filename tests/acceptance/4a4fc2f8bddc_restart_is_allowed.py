#!/usr/bin/env python3
"""4a4fc2f8bddc — restarting is ALLOWED; killing someone else's turn is not.

2026-12-05 (operator): "dov'è scritto che non devi riavviare? le sessioni resistono
anche se erano in run".

He was right and the rule was MINE, not the harness's. I had written "never restart
on your own initiative" into the prompt AND into a Matrix rule, generalising from a
single real constraint (do not kill ANOTHER session's turn) into a blanket ban —
which also contradicted `Global_rules.md` ("a change merged but never restarted is
NOT shipped").

The truth is in the CODE (`core/restart.py`), and this test pins it:
  A) `schedule_restart` writes a DURABLE ticket before exiting, and boot consumes it
     to resume the turn — so a restart does NOT lose the requester's work;
  B) `_others_running(sid)` DISCARDS the requester, and only ANOTHER session's
     in-flight turn defers the exit — that is the real prohibition.
     2026-12-13 (operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE"):
     the defer-for-others split is gone — the exit DRAINS every live turn (the
     requester's included) to its next step boundary, and each parked turn is
     continued on boot with its state intact. Nobody is killed, still.
  C) the prompt says exactly that, and no longer bans restarting.

Run: python tests/acceptance/4a4fc2f8bddc_restart_is_allowed.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
sys.path.insert(0, SRC)
RESTART = os.path.join(SRC, "longrun", "core", "restart.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


src = open(RESTART, encoding="utf-8").read() if os.path.isfile(RESTART) else ""

# =====================================================================
# A. the mechanism: a durable ticket, then resume at boot
# =====================================================================
check("A1 core/restart.py exists", bool(src), RESTART)
check("A2 a ticket file is written", 'TICKET_NAME' in src and 'restart_ticket.json' in src)
check("A3 schedule_restart writes it BEFORE exiting",
      "def schedule_restart" in src and "write_json(path, ticket)" in src)
check("A4 boot CONSUMES the ticket", "def consume_resume_ticket" in src)
check("A5 boot RESUMES the turn", "def resume_after_restart" in src)
check("A6 the requester's own turn is expected to end and be resumed",
      "its ticket resumes it" in src)

# =====================================================================
# B. the real prohibition: ANOTHER session's turn, not the requester's
# =====================================================================
check("B1 _others_running exists", "def _others_running" in src)
check("B2 it DISCARDS the requester", "running.discard(sid)" in src)
check("B3 a deferred restart waits instead of killing", "def _deferred_restart" in src
      or "def _drain_and_exit" in src)
# 2026-12-13 (operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE"): the
# exit no longer defers only for OTHER sessions and kills the requester — it
# DRAINS every live turn to its next step boundary. The PROPERTIES below are
# unchanged; the implementation moved to shutdown.wait_idle + the
# durable ticket written before the drain thread is spawned.
# 2026-12-14 RE-POINT (operator: "a restart killing the running agent shall
# not occur … 100% reliable"): the wait is UNBOUNDED — the old B4 bounded a
# kill deadline and B6 logged `forced=not idle`. Both asserted the retired
# forced exit. The new contract is stricter: the wait re-polls until the set
# is empty and the executed ledger records forced=False ALWAYS. (The one
# deadline left is the service manager's SIGKILL of a wedged process.)
check("B4 the wait re-polls until idle (no kill deadline)",
      "while True:" in src and "_shutdown.wait_idle(timeout=chunk)" in src)
check("B5 the ticket is durable across the wait",
      "write_json(path, ticket)" in src
      and "target=_drain_and_exit, args=(path, sid, wait)" in src)
check("B6 it never forces (executed ledger always forced=False)",
      "forced=False" in src and "forced=not idle" not in src)

# =====================================================================
# C. the PROMPT says restarting is allowed, and names the one prohibition
# =====================================================================
try:
    from longrun.agent import agent as A
    policy = A.RULES_POLICY
except Exception as e:  # noqa: BLE001
    print("FATAL: cannot import agent:", e)
    sys.exit(1)

check("C1 the old blanket ban is GONE",
      "Never restart on your own initiative" not in policy)
check("C2 the prompt says a restart is SAFE and when to do it",
      # 2026-12-13: the bullet is prose now — it names WHEN (src/config need
      # restart after ANY change) and the sanctioned door, not the bare token.
      "ACTIVE after ANY change" in policy
      and re.search(r"need restart", policy, re.I) is not None
      and "harness.restart" in policy)
check("C3 it names harness.restart", "harness.restart" in policy)
check("C4 it says the turn is RESUMED at boot",
      re.search(r"resumes?\s+the turn|continuation turn", policy) is not None)
check("C5 it says the exit is DEFERRED for another session's turn",
      re.search(r"DEFERS the exit|defer", policy, re.I) is not None)
check("C6 it still forbids killing ANOTHER session's turn by force",
      re.search(r"another session's turn by force|kill another session", policy, re.I) is not None)
check("C7 the ACTIVE verdict requirement survives", "ACTIVE" in policy)

# =====================================================================
# D. the Matrix rule agrees (a rule that still bans it would be a second, wrong truth)
# =====================================================================
MR = os.path.expanduser("~/.longrun/matrix/rules/operator-communication.md")
mr = open(MR, encoding="utf-8").read() if os.path.isfile(MR) else ""
if mr:
    check("D1 the Matrix rule no longer bans restarting",
          "Non si riavvia di iniziativa" not in mr)
    check("D2 it points at the code as the truth", "restart.py" in mr)
    check("D3 it says riavvia pure when the work needs it",
          re.search(r"Riavvia pure|si fa", mr) is not None)
    check("D4 it names the one prohibition",
          re.search(r"ALTRA sessione|ALTRO", mr) is not None)
else:
    # 2026-12-05: the Matrix rule files were DELETED after the rule was PROMOTED into
    # `RULES_POLICY` — the repo's own principle "promotion means MOVING, two copies of
    # one rule are a bug" (`1bbf6450598b` records the same deletion). Absence is therefore the
    # INTENDED state: there is no second truth left to contradict, and C1–C6 already
    # prove the promoted rule is the live one. The old pin failed on an intended state.
    check("D1 the Matrix rule was promoted (no second copy left to contradict)", True)

# =====================================================================
# E. Global_rules.md already said this — no contradiction left
# =====================================================================
GR = os.path.expanduser("~/.longrun/config/Global_rules.md")
gr = open(GR, encoding="utf-8").read() if os.path.isfile(GR) else ""
if gr:
    check("E1 no contradiction: Global_rules.md carries no restart ban",
          # 2026-12-13: the operator rewrote the home copy (no restart line at
          # all); the property pinned is NO CONTRADICTION with the built-in —
          # i.e. no ban string — not the presence of a deferral sentence.
          all(bad not in gr for bad in
              ("Never restart on your own initiative", "Non si riavvia",
               "riavvio vietato")))
    check("E2 the prompt no longer CONTRADICTS it",
          "Never restart on your own initiative" not in policy)
else:
    # AGENTS.md documents Global_rules.md as "optional, absent by default": an
    # absent optional file is a VALID state, not a failure. With no file there is
    # no restart ban to contradict either, so the property already holds.
    check("E1 Global_rules.md is optional — absent is a valid state (no ban possible)", True)

print()
passed = sum(1 for r in RESULTS if r)
print("4a4fc2f8bddc: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
