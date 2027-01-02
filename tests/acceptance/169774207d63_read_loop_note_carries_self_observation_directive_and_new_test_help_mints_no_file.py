#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (read-loop note carries the self-observation directive and) — pins wording/structure/call-shape in agent, harness; drift reddens it with the behaviour intact
"""169774207d63 — read-loop note carries the self-observation directive and
`new_test.py --help` mints no file.

WHY (measured 2026-12-27, autodebug round 2): the 19:23 telegram read-loop
recurrence fired AFTER live build 1.3.3+30.gb4b6f3a8 (restart ~19:17 CET)
through the read_loop lane (harness/read_loop.text), which — unlike the
repeat warn notes — carried no SELF-OBSERVATION directive, no count and no
named next call: the one lane that fired post-live was the one lane that
never classified the loop. Separately, `python3 scripts/new_test.py --help`
minted tests/acceptance/106a5842fc5f_help.py instead of printing usage.

Fix pinned here:
  A  the read-loop note as injected by agent.py carries the one-line
     SELF-OBSERVATION directive with the operator phrase, the read count
     and the named next action (externalize / take a different route).
  B  `new_test.py --help` and `-h` print usage, exit 0 and mint NO file.
  C  a normal slug still mints its file (no regression), via --print probe
     on the shipped allocator logic (source check, no side effect).
  D  no turn-stop introduced in the read-loop injection site.

Run: python3 tests/acceptance/169774207d63_*.py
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


SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()

# ---- A) read-loop injection carries the directive ---------------------------
_seg = SRC[SRC.index("from longrun.harness import read_loop"):]
_seg = _seg[:_seg.index("_obs_limit")] if "_obs_limit" in _seg else _seg[:3000]
check("A1 read-loop injection appends SELF-OBSERVATION directive",
      "SELF-OBSERVATION" in _seg and "recursive self observation and fix" in _seg,
      _seg[:300])
check("A2 directive interpolates the read count",
      "_rl_count" in _seg or "reads_this_turn" in _seg, _seg[:300])
check("A3 first READ LOOP line preserved (pins key on it)",
      "SYSTEM (harness) — READ LOOP:" in open(
          os.path.join(REPO, "src", "longrun", "harness", "read_loop.py"),
          encoding="utf-8").read())

# ---- B) new_test.py --help mints nothing ------------------------------------
_before = set(os.listdir(os.path.join(REPO, "tests", "acceptance")))
for _flag in ("--help", "-h"):
    _r = subprocess.run([sys.executable, "scripts/new_test.py", _flag],
                        cwd=REPO, capture_output=True, text=True, timeout=60)
    _after = set(os.listdir(os.path.join(REPO, "tests", "acceptance")))
    check("B %s exits 0, prints usage, mints no file" % _flag,
          _r.returncode == 0 and "new_test" in (_r.stdout + _r.stderr)
          and _after == _before,
          (_r.returncode, _r.stdout[:120], sorted(_after - _before)))

# ---- C) allocator still works ------------------------------------------------
NT = open(os.path.join(REPO, "scripts", "new_test.py"), encoding="utf-8").read()
check("C1 allocator still allocates on a slug (source)",
      "def allocate" in NT and "O_CREAT | os.O_EXCL" in NT)
check("C2 --print probe preserved",
      '"--print"' in NT, "")

# ---- D) no turn-stop at the injection site -----------------------------------
check("D1 no stop_reason/sys.exit in the read-loop injection segment",
      "stop_reason" not in _seg and "sys.exit" not in _seg, _seg[:200])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
