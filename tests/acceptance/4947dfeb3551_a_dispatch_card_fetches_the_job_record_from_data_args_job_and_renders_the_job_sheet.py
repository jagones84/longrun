#!/usr/bin/env python3
"""4947dfeb3551 — a dispatch card renders the job sheet, and the sheet comes from
the record fetched at `data.args.job`.

MEASURED before the fix (J141): 5 cards with data-tool="dispatch" in the live
transcript, `document.querySelectorAll('.jobsheet').length` -> 0. On disk: 53
persisted dispatch cards, **0** carrying a `data` key; `result` is the banner
PROSE ("Dispatched to A91 … as job J140 — …"), so the old payload chain
`data.data || data.output || data.result` fed `_jobSheet` a string it cannot
parse and it returned null every time. The sheet BRANCH always fired — the id was
simply read from the wrong place: it is on `data.args.job` (detached dispatch,
src/longrun/agent/agent.py:3137), and `GET /api/jobs/<id>` (orchestration.py:354)
returns `JOBS.detail(jid)` — the record `_jobSheet` reads (`id`, `aim`,
`coordinator`, `agents`, `status`, deps, labels, priority).

This pin reads the shipped JS as text (no browser) and guards the three things
that made the sheet invisible: WHERE the id is read, THAT the record is fetched
from the documented endpoint, and THAT the chip is wired.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CARDS = os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(CARDS, encoding="utf-8") as fh:
    SRC = fh.read()


def fn_body(sig, maxlen=8000):
    """The body of a top-level function, by brace counting (the `\\n}` regex the
    older pin warns about stops at the first nested close)."""
    i = SRC.find(sig)
    if i < 0:
        return ""
    j = SRC.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, min(len(SRC), j + maxlen)):
        if SRC[k] == "{":
            depth += 1
        elif SRC[k] == "}":
            depth -= 1
            if depth == 0:
                return SRC[j:k + 1]
    return SRC[j:j + maxlen]


SHEET = fn_body("function _jobSheet(payload)")
INTO = fn_body("function _jobSheetInto(card, jid)")
UPD = fn_body("function updateToolCard(data, root)")

# ---- A: the id is read from the DOCUMENTED location, args FIRST --------------
check("A1 _jobSheet accepts an error answer without throwing",
      "if (!rec || rec.error) return null;" in SHEET)
check("A2 the id lives in rec.id / job / job_id", "rec.id || rec.job || rec.job_id" in SHEET)
check("A3 the sheet branch reads data.args.job (not only the result prose)",
      "_argsObj(data.args)" in UPD and "_a.job || _a.job_id" in UPD)
check("A4 the id is validated as a J-number before use",
      "/^J\\d+/i.test(String(_a.job" in UPD)
check("A5 the old payload chain survives ONLY as the inline fallback",
      "data.data || data.output || data.result" in UPD)

# ---- B: the record is FETCHED from the one documented endpoint ---------------
check("B1 the sheet fetches GET /api/jobs/<id>",
      re.search(r'api\("GET",\s*"/api/jobs/"\s*\+\s*encodeURIComponent\(', INTO) is not None)
check("B2 the fetched record feeds the SAME renderer (no second sheet builder)",
      re.search(r"const\s+sh\s*=\s*_jobSheet\(rec\)", INTO) is not None
      and SRC.count("className = \"jobsheet\"") == 1)
check("B3 the in-flight marker stops the two events of one dispatch fetching twice",
      # 2026-12-13 (JAG-669b): the guard is `jsflight` (in-flight), separate from
      # the permanent `jsheet` binding — the second event of one dispatch sees the
      # marker and returns before fetching; the terminal event re-reads via
      # `_refreshJobSheet`. The old single-marker form is superseded.
      "card.dataset.jsflight" in INTO and "=== full" in INTO
      and "card.dataset.jsheet = full" in INTO)
check("B4 a failed fetch is never a silent hole",
      # The catch releases ONLY the in-flight marker (so a later event retries)
      # and logs — it must NOT delete `jsheet`, which is the card's permanent
      # binding. Deleting the binding would unbind the card, not retry it.
      ".catch(" in INTO and "delete card.dataset.jsflight" in INTO
      and "console.debug(" in INTO)

# ---- C: the chip is wired ----------------------------------------------------
check("C1 the sheet emits a .jt-job chip carrying data-job",
      'class="jt jt-job"' in SHEET and "data-job=" in SHEET)
check("C2 the chip's click opens the job thread",
      re.search(r'querySelectorAll\("\.jt-job"\)', SHEET) is not None
      and "_showJobThread(c.dataset.job)" in SHEET)
# 2026-12-13: the sheet is linkified WITH agents (`_linkJobs(sh.innerHTML, true)`);
# the link+wire contract is unchanged, so the call is matched with or without it.
check("C3 the fetched sheet is linkified AND wired in the same breath",
      "_linkJobs(sh.innerHTML" in INTO and "_wireJobChips(sh)" in INTO)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
