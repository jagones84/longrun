#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the job-completion notice is machine-authored, chip-able, coalesced.) — pins wording/structure/call-shape in util; drift reddens it with the behaviour intact
"""49bbed3b1bbc — the job-completion notice is machine-authored, chip-able, coalesced.

WHY (measured 2026-12-09, operator screenshot: a harness notice rendered as HIS OWN
message): `JobRegistry._notice_text` builds a block NO model wrote, `inbox.deliver`
hands it to the assigner session as `role="user"` with NO marker, so the chat paints
machine text in the operator's own style; its one actionable line was a `job.get
{"job":…}` CODE span that `_linkJobsIn` deliberately refuses to chip; and N finished
jobs cost N turns (measured: 3 jobs = 3 turns), which is the WebUI flicker.

Measured on the real jobs.json: 14 of 113 finished notices lost the ONLY clickable
line to the `[:1800]` slice when it sat last.

Run: python3 tests/acceptance/49bbed3b1bbc_*.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.orchestrate.jobs import JobRegistry  # noqa: E402

# A 6-worker job whose digests overflow the 1800-char budget — the shape that
# used to push the job reference past the slice.
JOB = {
    "id": "J146",
    "status": "done",
    "aim": "FIX the WebUI approval card (unreadable, duplicated text) AND the "
           "mechanical reason it is fed useless proposals",
    "runs": {"A%d" % i: {"state": "done", "result": "R" * 600} for i in range(6)},
}

notice = JobRegistry._notice_text(JOB)

# 1. The machine marker the SPA renders as a NOTICE (agent.py HARNESS_MARK).
check("the notice carries the harness marker", notice.startswith("[harness] "),
      notice[:40])

# 2. The literal command is GONE (a command in prose is copyable data, and its
#    code span is exactly what _linkJobsIn refuses to chip).
check("the literal job.get command is dropped", "job.get" not in notice,
      notice[-200:])

# 3. The ONE plain-prose reference survives the [:1800] slice even with 6 workers.
check("the job reference survives the slice", "Open the job thread: J146." in notice,
      "len=%d tail=%r" % (len(notice), notice[-80:]))

# 4. It is plain prose, not a code span: `_linkJobsIn` chips a bare `J146`.
_ref = notice.split("Open the job thread:", 1)[-1]
check("the job reference is plain prose (no backticks)",
      "`" not in _ref.split("\n")[0], _ref[:60])

# 5. The aim is still carried (the brief the operator asked to see).
check("the aim is carried", "Aim: FIX the WebUI approval card" in notice, notice[:200])

# 6. The SPA renders a `[harness] `-prefixed user turn as a notice, not a YOU
#    bubble — pinned at the source of the ONE renderer both paths use.
_pwa = open(os.path.join(REPO, "webui", "assets", "app", "03-pwa.js"),
            encoding="utf-8").read()
check("the SPA renders the marker as a notice, not a user bubble",
      # 2026-12-13: the literal is the shared `_HM` constant (03-pwa.js:457).
      ('startsWith("[harness] ")' in _pwa or 'startsWith(_HM)' in _pwa)
      and "hnote" in _pwa, "03-pwa.js")

# 7. Coalescing: a delivery that finds a turn in flight (or just started) is
#    QUEUED, so N notices cost ONE turn.
_inbox = open(os.path.join(REPO, "src", "longrun", "util", "inbox.py"),
              encoding="utf-8").read()
check("a notice behind a live/recent turn is queued, not a new turn",
      "_recent_turn(sid)" in _inbox and "_mark_turn(sid)" in _inbox, "inbox.py")

# 8. `_toolArgsText("batch", …)` shows EVERY brief instead of one escaped blob.
_tc = open(os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js"),
           encoding="utf-8").read()
check("the batch card has its own args branch", 't === "batch"' in _tc, "04-toolcards.js")
check("the batch branch renders each member through the dispatch formatter",
      re.search(r't === "batch"[\s\S]{0,600}?_toolArgsText\(sub', _tc) is not None,
      "04-toolcards.js")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
