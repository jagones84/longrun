#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the harness wire mark is added exactly once so a chip never shows a doubled harness prefix) — pins wording/structure/call-shape in agent, webui/03-pwa.js; drift reddens it with the behaviour intact
"""82f0341cde6d — the harness wire mark is added exactly once so a chip never shows a doubled harness prefix

WHY: observed LIVE 2026-12-27 — the diagnostics note the turn loop drains reached
the wire as `[harness] [harness] Auto-diagnostics: …`. `_inject` already applies
`HARNESS_MARK` (`harness_wrap`), so a caller that ALSO passes a `[harness] `-prefixed
string doubles it. The SPA (`webui/assets/app/03-pwa.js`) strips only ONE mark, so
the operator saw the stray second one (`⚙ [harness] Auto-diagnostics…`). The prefix
has ONE home: `harness_wrap`, which is now IDEMPOTENT.

Deterministic, no live server, no network.
Run: python3 tests/acceptance/82f0341cde6d_the_harness_wire_mark_is_added_exactly_once_so_a_chip_never_shows_a_doubled_harness_prefix.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-mark-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as S  # noqa: E402
from longrun.agent import agent as A  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


MARK = S.HARNESS_MARK
check("the mark is the expected literal", MARK == "[harness] ", repr(MARK))

# 1. A plain payload gets exactly one mark.
plain = A.harness_wrap("Observation for tool shell:\nhi")
check("plain payload carries exactly one mark",
      plain["content"] == MARK + "Observation for tool shell:\nhi"
      and plain["content"].count(MARK) == 1, plain["content"])
check("harness_wrap keeps the user role", plain["role"] == "user")

# 2. An ALREADY-marked payload is NOT doubled (the regression).
pre = A.harness_wrap(MARK + "Auto-diagnostics: 1 active issue(s)")
check("an already-marked payload is not doubled",
      pre["content"] == MARK + "Auto-diagnostics: 1 active issue(s)"
      and pre["content"].count(MARK) == 1, pre["content"])

# 3. Idempotent for ANY payload that already starts with the mark (wrap twice).
for sample in (MARK, MARK + "x", MARK + "ctx_overflow: this turn",
               MARK + " system rules changed"):
    out = A.harness_wrap(A.harness_wrap(sample)["content"])["content"]
    check("wrap is idempotent for %r" % sample[:28], out.count(MARK) == 1
          and out.startswith(MARK) and not out.startswith(MARK + MARK), out[:60])

# 4. Wiring: the diagnostics drain passes the RAW note — the mark lives in _inject.
src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
_i = src.find("drain_auto_notes")
_drain = src[_i:_i + 400]
check("the drain call site passes the raw note (no doubled literal)",
      '_inject(_note, "observation")' in _drain
      and '"[harness] " + _note' not in _drain)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
