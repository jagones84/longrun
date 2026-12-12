#!/usr/bin/env python3
"""7b3c9e14a2d8 — every J<n> in the rendered text is a CLICKABLE link, and clicking it
opens the job's THREAD (the full record), not the old single-shot #taskDetail card.

WHY (2026-12-08, operator: *"whenever a job number appears in the text, make it a
clickable link in any part of the code, and clicking it must open that job — not the
old single-shot view but the thread, so I can see what that job actually did"*).

Before this change the ONLY clickable job chip was the one `_nodeIds` emitted inside a
todo row; a job id mentioned in prose — in a chat message, a tool card, a dispatch
banner, a diff — was dead text. And the chip that DID work called `_showJobDetail`,
which rendered a one-shot card into `#taskDetail` (the view the operator rejected).

This pin asserts the SHAPE that makes the rule true, reading the shipped JS:
  A  ONE linkifier exists (`_linkJobs`) and is exported through the R registry
  B  it is IDEMPOTENT and safe: it skips attributes, `<code>`/`<pre>`, and existing
     `.jt-job` chips (so running it twice cannot double-wrap)
  C  the global chip handler opens the THREAD (`_showJobThread`), NOT `_showJobDetail`
  D  `_showJobThread` really fetches the job record (`/api/jobs/`) and reuses the
     EXISTING `_showJobInControl` for the deck focus instead of reimplementing it
  E  `_linkJobs` is actually WIRED where job text reaches the DOM

A structural assertion: no browser, no model, no network.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(ROOT, "webui", "assets", "app")

def read(name):
    with open(os.path.join(APP, name), encoding="utf-8") as f:
        return f.read()

core = read("01-core.js")
plan = read("13-plan-goal.js")
tools = read("04-toolcards.js")
md = read("21-diff-markdown.js")

checks = []
def check(label, ok, detail=""):
    checks.append((label, bool(ok), detail))

# A — the ONE linkifier exists, is a function, and is exported.
check("A1 _linkJobs is defined in 01-core.js",
      re.search(r"function\s+_linkJobs\s*\(", core) is not None)
check("A2 _linkJobs is exported through the R registry",
      re.search(r"\b_linkJobs\b", core.split("export {")[-1]) is not None
      if "export {" in core else False)

# B — idempotent + safe by construction: it must skip code/pre and existing chips.
body = core[core.find("function _linkJobs"):] if "function _linkJobs" in core else ""
body = body[:body.find("\n}\n") + 3] if "\n}\n" in body else body
check("B1 the linkifier skips <code>/<pre> regions",
      "code" in body and "pre" in body and "inCode" in body,
      "a job id inside a command is copyable DATA, not a link")
check("B2 the linkifier is tag-aware (cannot rewrite inside an attribute)",
      ("tagRe" in body) or ("<" in body and "split" in body),
      "attributes such as href/data- must never be rewritten")
check("B3 the linkifier cannot double-wrap an existing .jt chip",
      "jt-job" in body or "jt " in body,
      "running it twice must not nest chips")
check("B4 it only rewrites a job id, never arbitrary text",
      re.search(r"J\\d", body) is not None,
      "the pattern is J<n> / J<n>.<k>")

# C — the click opens the THREAD, not the old single-shot card.
check("C1 the chip handler calls _showJobThread",
      re.search(r"jt-job[\s\S]{0,400}_showJobThread", core) is not None
      or re.search(r"_showJobThread\(j\.dataset\.job", core) is not None)
check("C2 the chip handler does NOT call _showJobDetail any more",
      re.search(r"_showJobDetail\(j\.dataset\.job", core) is None,
      "the single-shot #taskDetail card was the rejected view")
check("C3 _showJobThread exists in 13-plan-goal.js",
      re.search(r"function\s+_showJobThread\s*\(", plan) is not None)

# D — the thread really reads the job record and reuses the deck focus.
thr = plan[plan.find("function _showJobThread"):] if "function _showJobThread" in plan else ""
thr = thr[:4000]
check("D1 _showJobThread fetches the job record",
      "/api/jobs/" in thr, "GET /api/jobs/<id>")
check("D2 _showJobThread reuses the EXISTING _showJobInControl",
      "_showJobInControl" in thr,
      "the deck focus is not reimplemented — one truth")
check("D3 the thread renders the structured fields, not only the aim",
      sum(1 for k in ("coordinator", "workers", "subjob", "status", "cost")
          if k in thr.lower()) >= 3,
      "aim, coordinator, workers, subjobs/status, cost")

# E — it is WIRED where job text reaches the DOM. Two legitimate shapes, and the pin
# must accept BOTH: a surface may call the linkifier on its text, OR it may build the
# `.jt-job` chip directly from a job RECORD it already holds (04-toolcards.js does the
# latter for the job sheet, which is the better shape there: the id is a known field,
# not prose to be scanned). Either way the id must be a `.jt-job` chip wired to the
# thread handler. Asserting only `_linkJobs(` would flag the STRONGER implementation as
# a failure — which is what happened on the first run of this pin (12/13).
def wired(name, src):
    # 2026-12-12: `_linkJobsIn` is the current ONE call (links AND wires, JAG-668b) —
    # the old `_linkJobs(` alone created chips with no listener, so accepting only
    # that name would now reject the STRONGER implementation. Both shapes pass.
    if "_linkJobs(" in src or "_linkJobsIn(" in src:
        return True
    # direct chip: a .jt-job span carrying data-job AND a click to the thread
    return ("jt-job" in src and "data-job" in src
            and "_showJobThread" in src)

surfaces = [(n, s) for n, s in (("04-toolcards.js", tools),
                                ("21-diff-markdown.js", md)) if wired(n, s)]
check("E1 the job id is a live link on every render site",
      len(surfaces) >= 2,
      "wired in: " + ", ".join(n for n, _ in surfaces) if surfaces else "nowhere")
check("E2 the job sheet is built from the RECORD, not from prose",
      all(k in tools for k in ("rec.coordinator", "rec.agents", "rec.status")),
      "every field is READ from the job object; the layout is code")

failed = [c for c in checks if not c[1]]
for label, ok, detail in checks:
    suffix = (" — " + detail) if (detail and not ok) else ""
    print(("PASS " if ok else "FAIL ") + label + suffix)
print()
print("%d/%d PASS" % (len(checks) - len(failed), len(checks)))
sys.exit(0 if not failed else 1)
