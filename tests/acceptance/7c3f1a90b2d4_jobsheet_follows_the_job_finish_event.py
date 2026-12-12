#!/usr/bin/env python3
"""7c3f1a90b2d4 — a card's job sheet follows the job's TERMINAL event.

MEASURED (operator, live transcript): a `dispatch` card rendered
`job J141 · created` and STILL said `created` after the feed had already printed
`job J141 finished (done)`. The sheet is painted once, at `tool.result`, and
nothing re-read the record afterwards, because the renderer refuses on its own
marker (`card.dataset.jsheet === jid` returns) and on the presence of a rendered
`.jobsheet` (`if (!body || body.querySelector(".jobsheet")) return`). Both guards
are right for the SECOND event of ONE dispatch and wrong for the terminal one, so
`status`/`ended`/`notified` could never reach the card without an F5.

Three parts, each necessary on its own — pin each one:
A. the card<->job binding (`data-jsheet`) is PERMANENT and the in-flight guard is
   its own key, or the refresh fetch is a no-op;
B. a re-fetch REPLACES the rendered sheet in place, or the fresh record paints
   into nothing;
C. `_refreshJobSheet(jid)` finds the bound cards in the DOM and the feed's ONE
   `_FEED_REFRESH` table (live SSE *and* replayed backlog) calls it for
   `job.finished`, `sj.done` and `bgjob.finished`.

Static pin: reads the shipped JS as text (no browser, no server) and runs
`node --check` on both modules when node exists.
"""
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(REPO, "webui", "assets", "app")
CARDS = os.path.join(APP, "04-toolcards.js")
FEED = os.path.join(APP, "15-feed.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def fn_body(src, sig, maxlen=8000):
    """Body of a top-level function by brace counting (a `\n}` regex stops at the
    first nested close)."""
    i = src.find(sig)
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, min(len(src), j + maxlen)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[j:k + 1]
    return src[j:j + maxlen]


SRC = read(CARDS)
FEED_SRC = read(FEED)
INTO = fn_body(SRC, "function _jobSheetInto(card, jid)")
REFRESH = fn_body(SRC, "function _refreshJobSheet(jid)")
SHEET = fn_body(SRC, "function _jobSheet(payload)")

# ---- A: the binding is permanent, the in-flight guard is its own key ---------
check("A1 _jobSheetInto exists with a body", bool(INTO))
check("A2 the second fetch is no longer refused by the card's own marker",
      "jsheet === jid) return" not in INTO)
check("A3 the card<->job binding is (re)set on every call",
      "card.dataset.jsheet = full" in INTO)
check("A4 the in-flight guard is a SEPARATE key",
      "card.dataset.jsflight = full" in INTO and "jsflight === full) return" in INTO)
check("A5 the in-flight key is released on BOTH the resolve and the reject path",
      INTO.count("delete card.dataset.jsflight") == 2,
      INTO.count("delete card.dataset.jsflight"))
check("A6 the binding survives a failed fetch so a later event retries",
      "delete card.dataset.jsheet" not in INTO)
check("A7 the record still comes from the ONE documented endpoint",
      re.search(r'api\("GET",\s*"/api/jobs/"\s*\+', INTO) is not None)
check("A8 the fetched record feeds the SAME renderer (no second builder)",
      "_jobSheet(rec)" in INTO and SRC.count('className = "jobsheet"') == 1)

# ---- B: a refresh REPLACES, it never stacks and never blanks --------------
check("B1 a rendered sheet is REPLACED in place", "prev.replaceWith(sh)" in INTO)
check("B2 the old 'already has a sheet -> bail' render guard is gone",
      'body.querySelector(".jobsheet")) return' not in INTO)
check("B3 the fetch failure is never a silent hole",
      ".catch(" in INTO and "console.debug(" in INTO)
check("B4 the first paint still APPENDS when the card has no sheet",
      "else body.appendChild(sh)" in INTO)

# ---- C: the DOM-driven refresh + the feed's ONE table ----------------------
check("C1 _refreshJobSheet(jid) exists with a body", bool(REFRESH))
check("C2 it finds the bound cards from the DOM (no registry to go stale)",
      re.search(r'querySelectorAll\("\s*\.toolcard\[data-jsheet\]"\s*\)', REFRESH) is not None)
check("C3 it normalises the id and refuses a non-J id instead of fetching",
      "_fullJ(" in REFRESH and "if (!/^J" in REFRESH and "i.test(full)" in REFRESH)
check("C4 it refreshes ONLY the card bound to that job",
      re.search(r"_fullJ\(card\.dataset\.jsheet\)\s*===\s*full", REFRESH) is not None)
check("C5 it is exported from the module",
      re.search(r"export \{[^}]*_refreshJobSheet", SRC) is not None)
check("C6 the feed imports it from 04-toolcards",
      re.search(r"import \{[^}]*_refreshJobSheet[^}]*\} from '\./04-toolcards\.js'",
                FEED_SRC) is not None)
check("C7 job.finished re-reads the sheet (the terminal publish of a job)",
      re.search(r'"job\.finished":\s*ev => \{[^}]*_refreshJobSheet', FEED_SRC) is not None)
check("C8 sj.done re-reads the sheet (a Session Job's terminal event names its job)",
      re.search(r'"sj\.done":\s*ev => \{[^}]*_refreshJobSheet', FEED_SRC) is not None)
check("C9 bgjob.finished is wired too (it is refused by id, not by omission)",
      re.search(r'"bgjob\.finished":\s*ev => \{[^}]*_refreshJobSheet', FEED_SRC) is not None)
TABLE = fn_body(FEED_SRC, "const _FEED_REFRESH = {", 20000)
REPLAY = fn_body(FEED_SRC, "function _feedReplay(ev)", 20000)
check("C10 the wiring rides the ONE table both live SSE and replay read",
      TABLE.count("_refreshJobSheet") == 3
      and re.search(r"_FEED_REFRESH\[kind\]", REPLAY) is not None
      and re.search(r"Object\.keys\(_FEED_REFRESH\)", FEED_SRC) is not None,
      TABLE.count("_refreshJobSheet"))

# ---- D: the module still parses -------------------------------------------
try:
    for path in (CARDS, FEED):
        r = subprocess.run(["node", "--check", path], capture_output=True, text=True)
        check("D " + os.path.basename(path) + " parses (node --check)",
              r.returncode == 0, (r.stderr or "")[:300])
except FileNotFoundError:
    print("SKIP node --check (node not installed)")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
