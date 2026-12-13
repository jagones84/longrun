#!/usr/bin/env python3
"""5e3cd3d6eeb1 — the delegation banner and the agent reply carry a clickable job link.

Operator: the job id/link must be present in THREE places — the input to the
 delegated agent, that agent's answer back, and the job sheet. Measured state before
 this change: (1) the banner ends with a plain-prose 'Open the job thread: J<nn>.'
 (jobs.py:1888, landed earlier) — a chip; (2) the job sheet's own chip is wired inline
 (04-toolcards.js:643-646) BUT the sheet's OTHER text (aim, coordinator, comments)
 never went through _linkJobs, so a J-id mentioned there was plain text; (3) the
 delegation RESULT text rendered into `.tc-out` via textContent — no chip possible.

The fix linkifies the sheet after its append (04-toolcards.js:757) and switches the
`.tc-out` write to escape+linkify for the job-carrying tools (subagent/dispatch/job.*/sj.*).

Pinned as text on the shipped JS (no browser).
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*p):
    with open(os.path.join(REPO, "webui", "assets", "app", *p), encoding="utf-8") as fh:
        return fh.read()


CARDS = _read("04-toolcards.js")
CORE = _read("01-core.js")

# ---- 1. the sheet's OTHER text is linkified too ---------------------------
# 2026-12-13: the sheet is linkified WITH agents (`_linkJobs(sh.innerHTML, true)`),
# so the pattern accepts the optional `, true` — the link+wire contract is unchanged.
check("1 _jobSheet insertion linkifies the sheet and wires its chips",
      re.search(r"appendChild\(_sheet\)[\s\S]{0,400}_linkJobs\(_sheet\.innerHTML(?:, true)?\)[\s\S]{0,80}_wireJobChips\(_sheet\)",
                CARDS) is not None)

# ---- 2. the delegation result text gets a chip ---------------------------
check("2 the .tc-out write is escape+linkify for job-carrying tools",
      re.search(r"_isJobText[\s\S]{0,400}outEl\.innerHTML\s*=\s*_linkJobs\(esc\(", CARDS) is not None)
check("3 the job tools that get the treatment",
      all(t in CARDS for t in ('"subagent"', '"dispatch"', 'startsWith("job")', 'startsWith("sj")')))
check("4 other tools keep the raw textContent write",
      re.search(r"outEl\.textContent\s*=\s*\(body && !_hasWeb\)", CARDS) is not None)
check("5 the wire rides with the link (a chip is dead unless wired)",
      re.search(r"_linkJobs\(esc\([\s\S]{0,120}_wireJobChips\(outEl\)", CARDS) is not None)

# ---- 3. the server banner keeps the prose line ---------------------------
with open(os.path.join(REPO, "src", "longrun", "orchestrate", "jobs.py"),
          encoding="utf-8") as fh:
    JOBS = fh.read()
check("6 the banner producer keeps the plain-prose link",
      'Open the job thread: %s.' % "% jid" in JOBS
      or re.search(r"Open the job thread: .*% jid", JOBS) is not None)
check("7 the bare copyable command is gone; the prose link is the ONE reference",
      # 2026-12-13: jobs.py:1951 DROPPED the literal `job.get {"job":…}` command
      # (a CODE span _linkJobsIn refuses to chip); the plain prose line is the
      # single actionable reference, emitted early.
      'call job.get {"job"' not in JOBS and "Open the job thread:" in JOBS)

# ---- 4. the helpers exist and are exported -------------------------------
check("8 _linkJobs is exported by 01-core",
      re.search(r"export \{[^}]*_linkJobs[^}]*\}", CORE) is not None)
check("9 04-toolcards imports _linkJobs and _wireJobChips",
      re.search(r"import \{[^}]*_linkJobs[^}]*\} from './01-core.js'", CARDS) is not None
      and re.search(r"import \{[^}]*_wireJobChips[^}]*\} from './01-core.js'", CARDS) is not None)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
