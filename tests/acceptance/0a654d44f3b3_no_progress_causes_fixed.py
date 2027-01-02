#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (c — the two measured causes of the 05:32 `no progress` footer.) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""a25c20261229c — the two measured causes of the 05:32 `no progress` footer.

Screenshot 2026-12-29 05:32 (session A25): footer "no progress · 2m 41s ·
32 rounds" under an answer that itself listed unfinished work. Two
causes, both fixed here:

1. `evolve.create` on an existing branch was a hard refusal
   ("branch %r already exists"). The delegating session re-emitted it
   verbatim for many rounds — identical refusals, zero new facts —
   until the fact-free cap stopped the turn. Create is now an
   idempotent REUSE (ok=True, reused=True) when the branch exists.

2. Fact-free recovery required OPEN steps. That turn had an empty plan,
   so even with the recovery machinery merged, nothing fired. Recovery
   now also fires with no open steps (bounded by the same
   `no_progress_recoveries` config); the nudge adapts (write the plan /
   take the named next call / deliver the result).

This pin locks:
  A  evolution.create on an existing branch returns ok+reused (no error);
  B  the fact-free recovery condition no longer requires _np_open;
  C  the recovery text has the empty-plan wording;
  D  keepgoing recovery bound still applies (config >= 1).

Deterministic: no model, no network. The create-reuse check runs against
the REAL repo state read-only (branch existence only, no mint).
Run: python3 tests/acceptance/0a654d44f3b3_no_progress_causes_fixed.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


os.environ["LONGRUN_EVO_ENABLED"] = "1"  # test seam: reach reuse path, not SELF_EVOLUTION_OFF
from longrun.core import evolution as EV  # noqa: E402

# A: pick a branch that exists in this repo (the integration branch's own
# experiment namespace is not needed — any evo/* branch proves the path;
# fall back to a source-text assertion when the repo has none).
import subprocess  # noqa: E402

_r = subprocess.run(["git", "-C", REPO, "branch", "--list", "evo/*",
                     "--format=%(refname:short)"],
                    capture_output=True, text=True)
_existing = [b.strip() for b in _r.stdout.splitlines() if b.strip()]
SRC_EV = open(os.path.join(REPO, "src", "longrun", "core", "evolution.py"),
              encoding="utf-8").read()
if _existing:
    _name = _existing[0].split("/", 1)[-1]
    _res = EV.create(_name)
    check("A create(existing) is idempotent reuse, not a refusal",
          _res.get("ok") is True and _res.get("reused") is True,
          str(_res)[:200])
else:
    check("A create(existing) reuse branch present in source",
          '"reused": True' in SRC_EV)
check("A2 no hard 'already exists' refusal remains in create()",
      '"error": "branch %r already exists"' not in SRC_EV)

SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
check("B fact-free recovery does not require _np_open",
      "if _np_open and _np_recoveries < _np_max:" not in SRC
      and "if _np_recoveries < _np_max:" in SRC)
check("C empty-plan recovery wording exists",
      "refused repeats" in SRC and "todo.write them first" in SRC)
check("C2 recovery event carries empty_plan flag",
      "empty_plan=not _np_open" in SRC)

from longrun.plan import keepgoing as KG  # noqa: E402
check("D recoveries bound still configured (>=1)",
      int(KG.cfg().get("no_progress_recoveries", 0) or 0) >= 1)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
