#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the delegation banner carries a plain-prose job link, in BOTH producers.) — pins wording/structure/call-shape in agent, orchestrate, src/longrun/agent; drift reddens it with the behaviour intact
"""64111e913d8b - the delegation banner carries a plain-prose job link, in BOTH producers.

Operator: "non vedo nessun hyperlink del job J133, ne nella risposta dell'agente che
hai delegato ne nel tuo input a quell'agente". Traced: the banner's ONLY job id sits
inside a CODE span (jobs.py:1882, `Full record: call job.get {"job":"J133"}`), which
the WebUI's _linkJobs deliberately leaves copyable — so NO chip was ever generated.
The fix appends one PLAIN-PROSE line ("Open the job thread: J<nn>.") after the command
in the SAME producer that builds the banner; _linkJobs turns that prose id into the
clickable .jt-job chip that opens _showJobThread.

Pinned as text on the shipped sources (no browser): BOTH producers append the prose
line, the copyable command is NOT removed, and the id is OUTSIDE any code formatting.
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
    with open(os.path.join(REPO, *p), encoding="utf-8") as fh:
        return fh.read()


JOBS = _read("src", "longrun", "orchestrate", "jobs.py")
AGENT = _read("src", "longrun", "agent", "agent.py")
CARDS = _read("webui", "assets", "app", "04-toolcards.js")

# ---- A. jobs.py: the banner producer appends the prose link ---------------
check("A1 jobs.py appends the plain-prose job-thread line",
      'Open the job thread: %s.' % "% jid" in JOBS
      or re.search(r"Open the job thread: .*% jid\)", JOBS) is not None,
      "prose line present" if "Open the job thread:" in JOBS else "ABSENT")
check("A2 the bare copyable command was dropped (jobs.py:1951)",
      # 2026-12-13: the literal command is intentionally GONE; the prose link is
      # the ONE actionable reference (a CODE span is not chippable).
      'call job.get {"job"' not in JOBS)
# the prose link is emitted EARLY, before the per-worker digests
_i = JOBS.find("Open the job thread:")
_j = JOBS.find("Delivery: this notice is queued")
check("A3 the prose link is emitted early in the same producer",
      _i >= 0 and _j > _i)

# ---- B. agent.py: the subagent banner says where to read, honestly --------
check("B1 agent.py banner keeps its Full record line",
      "Full record:" in AGENT)
# a subagent has NO job id; the banner must NOT invent one
check("B2 agent.py banner invents no fake job link",
      "Open the job thread" not in AGENT,
      "fake link present" if "Open the job thread" in AGENT else "no fake id")

# ---- C. the sheet chip is the same family, wired to the thread ------------
check("C1 _jobSheet renders a .jt-job chip with data-job",
      re.search(r'class="jt jt-job"\s+data-job', CARDS) is not None)
check("C2 _jobSheet wires the chip's click to _showJobThread",
      re.search(r"querySelectorAll\(\"\.jt-job\"\)\s*\.forEach", CARDS) is not None
      and "_showJobThread" in CARDS)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
