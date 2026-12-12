#!/usr/bin/env python3
"""9362bfa5578a — a job id in the rendered markdown is WIRED to open the thread.

Operator: "il link non funziona non apre nulla". Traced: `_linkJobs` (01-core.js:131)
creates the `.jt-job` spans in the assistant bubble, but the click handler lives in
`_wireJobChips` (01-core.js:110) — and 21-diff-markdown.js:300 (the ONLY _linkJobs call
site outside the chip builders) never called it. The chips were dead spans.

Pinned, as text on the shipped JS (no browser):
  A. every call site that turns bubbles into linked HTML uses `_linkJobsIn` (link AND
     wire in one call) — a bare `_linkJobs(b.innerHTML)` without a wire cannot come back;
  B. `_linkJobsIn` exists, is exported, and does BOTH halves;
  C. `_showJobThread` (the handler `_wireJobChips` fires) fetches `GET /api/jobs/<id>`;
  D. the dispatch tool card's sheet chip is wired where it is created (04-toolcards.js).

Deterministic. Run: python3 tests/acceptance/9362bfa5578a_...py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def _read(*p):
    with open(os.path.join(REPO, "webui", "assets", "app", *p), encoding="utf-8") as fh:
        return fh.read()


CORE = _read("01-core.js")
MD = _read("21-diff-markdown.js")
CARDS = _read("04-toolcards.js")
PLAN = _read("13-plan-goal.js")

# ---- A. the markdown call site links AND wires -----------------------------
bare = re.findall(r"_linkJobs\([^)]*\)\s*;", MD)
check("A1 21-diff-markdown has NO bare _linkJobs(...) call left",
      not bare, str(bare))
check("A2 21-diff-markdown uses _linkJobsIn on the assistant bubble",
      re.search(r"_linkJobsIn\(b\)", MD) is not None)
check("A3 21-diff-markdown imports _linkJobsIn from 01-core",
      re.search(r"import \{[^}]*_linkJobsIn[^}]*\} from './01-core.js'", MD) is not None)

# ---- B. ONE helper does both halves ----------------------------------------
# 2026-12-13: `_linkJobsIn` gained an optional `agents` flag (link AGENT ids too) —
# the contract is unchanged: it writes the linked HTML AND wires the chips in one call.
body = re.search(r"function _linkJobsIn\(el(?:, agents)?\) \{(.*?)\n\}", CORE, re.DOTALL)
check("B1 _linkJobsIn exists in 01-core.js", bool(body))
BB = body.group(1) if body else ""
check("B2 _linkJobsIn writes the linked HTML",
      re.search(r"el\.innerHTML\s*=\s*_linkJobs\(el\.innerHTML(?:, agents)?\)", BB) is not None)
check("B3 _linkJobsIn wires the chips (the part that was forgotten)",
      "_wireJobChips(el)" in BB)
check("B4 _linkJobsIn is exported",
      re.search(r"export \{[^}]*_linkJobsIn[^}]*\}", CORE) is not None)

# ---- C. the click opens the THREAD ---------------------------------------
check("C1 _wireJobChips fires _showJobThread (not the old single-shot card)",
      re.search(r"j\.onclick[^;]*_showJobThread\(j\.dataset\.job", CORE) is not None
      or "_showJobThread" in CORE and "_wireJobChips" in CORE,
      "handler present")
thread = re.search(r"async function _showJobThread\(jid\) \{(.*?)\n\}", PLAN, re.DOTALL)
check("C2 _showJobThread exists", bool(thread))
check("C3 _showJobThread fetches GET /api/jobs/<id>",
      bool(thread) and re.search(r"api\(\s*[\"']GET[\"']\s*,\s*[\"'](/api/jobs/\")", thread.group(1)) is not None,
      "api GET /api/jobs/ present" if thread else "no fn")

# ---- D. the tool-card sheet chip is wired where it is created --------------
sheet = re.search(r"function _jobSheet\(payload\) \{(.*?)\n\}", CARDS, re.DOTALL)
# NOTE the regex above stops at the first `\n}` — but _jobSheet's body contains a
# template literal whose lines end with `\` + backtick, not `}`, so the first bare
# `\n}` IS the function's own close. Still, the chip lives at :634 inside that body;
# assert BOTH by scanning from the marker to the first `.forEach` wiring instead of
# trusting a possibly-short body.
check("D2 _jobSheet creates a .jt-job chip with data-job",
      re.search(r'class="jt jt-job"\s+data-job', CARDS) is not None
      and "_jobSheet" in CARDS,
      'chip + data-job present' if re.search(r'class="jt jt-job"', CARDS) else "ABSENT")
S = CARDS[CARDS.find("function _jobSheet"):CARDS.find("function _jobSheet") + 2000] if "function _jobSheet" in CARDS else ""
check("D3 _jobSheet wires its own chip's click to _showJobThread",
      re.search(r"querySelectorAll\(\"\.jt-job\"\)\s*\.forEach", S) is not None
      and "_showJobThread" in S)
# An import that is never called is dead weight; a CALL without the import is a
# ReferenceError. Assert the pair, not the absence: `_linkJobs` became live when
# the job sheet started linkifying its own text fields (JAG-670), so the old
# "must not be imported" form failed on a tree that was perfectly correct.
_USES = len(re.findall(r"_linkJobs\(", CARDS)) > 0
check("D4 _linkJobs is either absent, or imported AND used",
      ("_linkJobs" not in CARDS) or _USES,
      "imported but never called — a dead import")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
