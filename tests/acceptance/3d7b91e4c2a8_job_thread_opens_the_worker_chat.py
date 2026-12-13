#!/usr/bin/env python3
"""3d7b91e4c2a8 — a job thread hands over the WORKER's chat door.

MEASURED 2026-12-12 (operator, live): *"i cant see in chat subagents tool used,
subagents chat whole ... subagents as was before in commit"*. The `dispatch` action
was retired (6ae55602) and every delegation became a detached JOB: the child runs
in its OWN session, so the nested live frames the old inline path fed into the
parent's chat cannot come back through that route. The job thread already lists
each subjob with status/assignment/result — but it offered no way to reach the one
place the activity really is: the worker's session.

The subjob record carries it: `handoffs[].to` is the worker's session id
(orchestrate/jobs.py:238-247 writes that receipt). The thread must render a door
per subjob and wire it through the SAME `_openSessionAt` the cross-chat links use
(one mechanism, not a second one).

Contract pinned here (static, no browser):
  A a subjob with a handoff renders a `.subopen` button carrying that session id;
  B a subjob with no handoff/session renders NO button (never a dead link);
  C the button opens the session through `_openSessionAt`, the existing door;
  D the file still parses (`node --check`).

Run: python3 tests/acceptance/3d7b91e4c2a8_job_thread_opens_the_worker_chat.py
"""
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "webui", "assets", "app", "13-plan-goal.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


text = open(SRC, encoding="utf-8").read()

# The subjob renderer, from its opener to the end of the thread function.
m = re.search(r"const subHtml = subs\.length \? subs\.map\(\(\[?\w+, s\]?\) => \{", text)
block = m.group(0) if m else ""
start = text.find(block) if block else -1
sub = text[start:start + 2600] if start >= 0 else ""
check("A0 the subjob renderer is present", bool(sub), "renderer not found")

check("A1 the subjob reads the worker session from its handoff",
      bool(re.search(r"handoffs", sub)) and bool(re.search(r"\.to\b", sub)), sub[:300])
check("A2 it falls back to a `session` field when there is no handoff",
      "s.session" in sub, sub[:300])
check("A3 a subjob WITH a session renders a `.subopen` button",
      "subopen" in sub and "data-open" in sub, sub[:300])
check("A4 the button is built ONLY when a session exists (no dead link)",
      bool(re.search(r"const openBtn = _wto\s*\n?\s*\? ", sub)), sub[:400])
check("A5 the button rides the subjob's own line",
      "+ openBtn" in sub, sub[:400])

# C: the wiring reuses the existing cross-chat door.
tail = text[text.find("const go = $(\"jobGoControl\")"):]
tail = tail[:900] if tail else ""
check("C1 every `.subopen` gets a click handler",
      re.search(r'querySelectorAll\("\.subopen"\)', tail) is not None, tail[:300])
check("C2 it opens through `_openSessionAt` (the ONE door), not a new mechanism",
      "_openSessionAt" in tail, tail[:300])
check("C3 the click does not bubble into the card's own toggle",
      "stopPropagation" in tail, tail[:300])

# D: the module still parses.
try:
    r = subprocess.run(["node", "--check", SRC], capture_output=True, text=True)
    check("D1 13-plan-goal.js parses (node --check)", r.returncode == 0,
          (r.stderr or "")[:300])
except FileNotFoundError:
    print("SKIP node --check (node not installed)")

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
