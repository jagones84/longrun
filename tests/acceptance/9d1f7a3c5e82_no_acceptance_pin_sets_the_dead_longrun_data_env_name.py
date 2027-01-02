#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (no acceptance pin may isolate itself with the DEAD `LONGRUN_DATA` name.) — pins wording/structure/call-shape in util; drift reddens it with the behaviour intact
"""9d1f7a3c5e82 — no acceptance pin may isolate itself with the DEAD `LONGRUN_DATA` name.

WHY (2026-12-30 janitor round): 5424efbbcfcf_repetition_cut.py set
`os.environ["LONGRUN_DATA"]` expecting an isolated data dir, but util/paths.py
reads `LONGRUN_DATA_DIR` / `LONGRUN_SESSIONS_DIR` — nothing reads the bare name.
The pin therefore wrote its sessions into the LIVE data directory, `load_session`
returned None and 6 assertions (B1, F1, F2, F3, F5, F6) failed forever on a
green harness. A dead isolation name is invisible: the test still runs.

Pin: no tests/acceptance file may assign the dead bare name; the two fixes must
keep the *_DIR / SESSIONS_DIR isolation.

Run: python3 tests/acceptance/9d1f7a3c5e82_no_acceptance_pin_sets_the_dead_longrun_data_env_name.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []
_DEAD = "LONGRUN_" + "DATA"          # built so this pin's own source carries no match
_SET = re.compile(r"environ\[\"" + _DEAD + r"\"\]|environ\.setdefault\(\"" + _DEAD + r"\"")


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


acc = os.path.join(REPO, "tests", "acceptance")
offenders = []
for fn in sorted(os.listdir(acc)):
    if not fn.endswith(".py"):
        continue
    path = os.path.join(acc, fn)
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        continue
    if fn == os.path.basename(__file__):
        continue   # this pin quotes the dead name to explain WHY it is dead
    if _SET.search(text):
        offenders.append(fn)

check("no acceptance pin isolates itself with the dead bare env name",
      not offenders, offenders)

_src = open(os.path.join(REPO, "src", "longrun", "util", "paths.py"), encoding="utf-8").read()
check("paths.py reads the DIR-suffixed env names the pins must set",
      "LONGRUN_DATA_DIR" in _src and "LONGRUN_SESSIONS_DIR" in _src)

for fn in ("5424efbbcfcf_repetition_cut.py", "a36188345680_scope_coherence.py"):
    p = os.path.join(acc, fn)
    if not os.path.exists(p):
        continue
    t = open(p, encoding="utf-8").read()
    check(fn.split("_")[0] + " isolates with LONGRUN_DATA_DIR",
          "LONGRUN_DATA_DIR" in t, fn)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
