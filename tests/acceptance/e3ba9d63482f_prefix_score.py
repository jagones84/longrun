#!/usr/bin/env python3
"""e3ba9d63482f — the prefix score warns BEFORE a trail on an early wrong hypothesis is paid for (E-1).

Source: arXiv:2609.31995 (CER) — predict the terminal reward from a prefix, then stop.
A prefix predictor gives +4.2 pp RM@8, reaches parity with 15.3% of the tokens and in RL
saves 52.7% of policy-and-judge tokens. Longrun's existing stopping aids read the
CONTINUATION (`keepgoing.decide`), the ALLOCATION (`difficulty.score`) or ONE call
(`_stuck_note`) — never the prefix. `harness/prefix_score.py` is that missing read: a
deterministic score over the turn's own tool trace that turns a bad early prefix into ONE
re-plan directive, then ONE honest hand-back (never a stop).

Contract:
  A a prefix below `min_steps` is noise, never a warning
  B a clean, productive prefix stays quiet
  C many DIFFERENT failures in a row cross the re-plan bar
  D a long, all-failing prefix crosses the hand-back bar
  E a stuck-on-ONE-contract prefix does NOT trigger (the per-call nudge owns that)
  F the note names the facts and says re-plan-once / hand-back; "continue" has no note
  G the stage machine issues at most one re-plan, then at most one hand-back
  H a disabled config never warns
  I the live seam is wired into the agent loop (before the hazard note)

Deterministic: pure module + a source read, no model, no network, no server.
Run: python3 tests/acceptance/e3ba9d63482f_prefix_score.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.harness import prefix_score as pf  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def card(tool, output, ok=True, exit_code=None):
    return {"tool": tool, "args": {}, "ok": ok, "output": output, "exit_code": exit_code}


OK = card("fs.read", "file contents", ok=True, exit_code=0)
F1 = card("shell.exec", "Error: unknown flag --x\nusage:", ok=False, exit_code=2)
F2 = card("shell.exec", "Traceback (most recent call last):\n  File ...", ok=False, exit_code=1)
F3 = card("fs.write", "permission denied", ok=False, exit_code=1)
F4 = card("shell.exec", "command not found: foo", ok=False, exit_code=127)
F4B = card("shell.exec", "command not found: foo", ok=False, exit_code=127)

# ── A · a short prefix is noise ─────────────────────────────────────────────
a = pf.score([F1, F2, F3])
check("A1 a short prefix scores zero", a["score"] == 0.0, a)
check("A2 and advises continue", a["advice"] == "continue", a)
check("A3 and says why", a.get("why") == "prefix-too-short", a)

# ── B · a clean, productive prefix stays quiet ──────────────────────────────
b = pf.score([OK] * 10)
check("B1 a productive prefix advises continue", b["advice"] == "continue", b)
check("B2 its score stays low", b["score"] < 0.60, b["score"])
check("B3 it counts the successes", b["successes"] == 10 and b["failures"] == 0, b)

# ── C · many DIFFERENT failures cross the re-plan bar ───────────────────────
c = pf.score([OK, OK, OK, F1, F2, F3, F4, F4B])
check("C1 four distinct failures are counted", c["distinct_failures"] == 4, c)
check("C2 the advice is a re-plan", c["advice"] == "replan", c)
check("C3 the score is at or above the re-plan bar", c["score"] >= pf.DEFAULTS["replan_at"], c["score"])
check("C4 and below the hand-back bar", c["score"] < pf.DEFAULTS["handback_at"], c["score"])

# ── D · a long, all-failing prefix crosses the hand-back bar ────────────────
d = pf.score([F1, F2, F3, F4] * 4)  # 16 calls, 4 distinct failures, no success
check("D1 the advice is a hand-back", d["advice"] == "handback", d)
check("D2 the score is at or above the hand-back bar", d["score"] >= pf.DEFAULTS["handback_at"], d["score"])
check("D3 nothing succeeded in this prefix", d["successes"] == 0, d)

# ── E · stuck on ONE contract does not trigger the prefix note ──────────────
e = pf.score([OK, OK, OK] + [card("shell.exec", "Error: bad arg", ok=False)] * 5)
check("E1 one failure signature only", e["distinct_failures"] == 1, e)
check("E2 the prefix stays quiet", e["advice"] == "continue", e)

# ── F · the note ────────────────────────────────────────────────────────────
check("F1 the re-plan note says to re-plan once", "Re-plan ONCE" in pf.note(c), pf.note(c)[:120])
check("F2 it names the distinct failures", "4" in pf.note(c), pf.note(c)[:120])
check("F3 the hand-back note names the unfinished step", "unfinished" in pf.note(d), pf.note(d)[:120])
check("F4 continue has no note", pf.note({"advice": "continue"}) == "")

# ── G · the stage machine ───────────────────────────────────────────────────
check("G1 a re-plan fires from stage 0", pf.should(c, 0) == 1)
check("G2 it does not fire twice", pf.should(c, 1) == 0)
check("G3 a hand-back fires from stage 0", pf.should(d, 0) == 2)
check("G4 a hand-back fires after a re-plan", pf.should(d, 1) == 2)
check("G5 it does not fire twice", pf.should(d, 2) == 0)
check("G6 continue never fires", pf.should(b, 0) == 0)

# ── H · a disabled config never warns ───────────────────────────────────────
off = pf.score([F1, F2, F3, F4] * 4, {"enabled": False, "min_steps": 6})
check("H1 disabled => continue", off["advice"] == "continue" and off["score"] == 0.0, off)

# ── I · the live seam ───────────────────────────────────────────────────────
source = open(os.path.join(SRC, "longrun", "agent", "agent.py"), encoding="utf-8").read()
hazard = source.find("Round 163 (arXiv:2611.26553")
seam = source.find("prefix_score as _pf")
check("I1 the agent loop imports the module", seam != -1)
check("I2 the seam runs before the hazard note", seam != -1 and seam < hazard)
check("I3 it is bounded by the per-turn stage", "_prefix_stage = 0" in source
      and "_prefix_stage = _pf_next" in source)
check("I4 it publishes its warning", 'publish("prefix.warning"' in source)

print("---")
passed = sum(RESULTS)
print("e3ba9d63482f: %d/%d PASS" % (passed, len(RESULTS)))
raise SystemExit(0 if passed == len(RESULTS) else 1)
