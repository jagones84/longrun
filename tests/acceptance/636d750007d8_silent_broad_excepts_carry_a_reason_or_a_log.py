#!/usr/bin/env python3
"""636d750007d8 — silent broad excepts carry a reason or a log

WHY: the 2026-12-15 audit measured 33 broad `except Exception/BaseException`
handlers in src/longrun whose whole body was `pass` with no comment on the
handler or pass line (base 6e0ed136) — indistinguishable, to the next reader,
between a designed fail-open (best-effort publish, cleanup that must not mask
the real outcome, an optional probe with an explicit fallback) and a silently
lost outcome. Each site was classified and now carries a reason comment, a
tightened exception type, or a log line. This pin locks the residue at zero
and the counter's existence, so a new silent swallow cannot land unreasoned;
scripts/check.sh ratchets the same count (baseline silent_excepts=0).

Run: python3 tests/acceptance/636d750007d8_silent_broad_excepts_carry_a_reason_or_a_log.py
"""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


counter = os.path.join(REPO, "scripts", "count_silent_excepts.py")
check("counter script exists", os.path.isfile(counter), counter)

out = subprocess.run([sys.executable, counter, REPO],
                     capture_output=True, text=True, timeout=120)
check("counter prints a single integer",
      out.returncode == 0 and out.stdout.strip().isdigit(),
      (out.returncode, out.stdout, out.stderr))
check("zero silent broad excepts in src/longrun",
      out.stdout.strip() == "0", out.stdout.strip())

baseline = open(os.path.join(REPO, "scripts", "guardrail-baseline.txt"),
                encoding="utf-8").read()
check("guardrail baseline ratchets silent_excepts=0",
      "\nsilent_excepts=0" in "\n" + baseline)

check_sh = open(os.path.join(REPO, "scripts", "check.sh"),
                encoding="utf-8").read()
check("check.sh wires the silent-excepts ratchet",
      "count_silent_excepts.py" in check_sh and "silent_excepts" in check_sh)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
