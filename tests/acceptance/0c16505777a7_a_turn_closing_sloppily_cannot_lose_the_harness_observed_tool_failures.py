#!/usr/bin/env python3
"""0c16505777a7 — a turn closing sloppily cannot lose the harness-observed tool failures

Operator mandate 2026-12-31. The REMAINS loop parses the agent's FREE-TEXT
closing block; when the model forgets the heading, writes it in a shape the
parser misses, or omits a failure it actually hit, the self-repair loop lost that
turn's failures. The harness, however, ALREADY journals every tool result, so it
KNOWS the turn's failed calls. `harness.plan.remains_reconcile` is the
reconciliation: the journal slice in, the failures the close did NOT name out,
plus the REMAINS items the loop must consume and a blind-spot flag.

This pin fixes the contract:

  1. `observed_failures` reads ONLY the failed tool rows of a journal slice
     (`tool.result` ok=false, `tool.blocked`, `tool.result.failed`), dedupes
     identical failures, and honours the `since` turn window;
  2. (a) a close that reads `nothing` while failures occurred still leaves them
     MISSING, and they become loop items — no observed failure is lost;
  3. (b) a close that NAMES the failures reflects them: nothing missing, no item,
     no duplicate;
  4. (c) a clean turn (no failures) appends nothing;
  5. (d) a MISSING closing block while failures occurred is the loop's blind
     spot, and the failures are filed in the autodebug register;
  6. `remains_loop.has_block` tells "closed with nothing" from "forgot to close";
  7. the turn-close hook is wired: `continue_remains_after_turn` carries the turn
     window (`since`) and the reconcile helper exists.

Deterministic: no server, no model, no sandbox. The home is redirected to a temp
dir BEFORE any longrun import, so the register write lands there, never the
operator's live `~/.longrun/autodebug`.
Run: python3 tests/acceptance/0c16505777a7_a_turn_closing_sloppily_cannot_lose_the_harness_observed_tool_failures.py
"""
import inspect
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-remains-rec-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_tmp, "home")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
for _k in ("LONGRUN_CONFIG_DIR", "LONGRUN_SESSIONS_DIR", "LONGRUN_DATA_HOME",
           "LONGRUN_DATA_DIR"):
    os.makedirs(os.environ[_k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import remains_reconcile as RR  # noqa: E402
from longrun.plan import remains_loop as RL  # noqa: E402
from longrun.agent import agent as AG  # noqa: E402
from longrun.util import paths  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: a non-dict journal entry is ignored, never raises",
      RR.observed_failures([None, 3, "x", {}]) == [])
check("self-test: an empty reconcile has no items",
      RR.reconcile("", [])["items"] == [] and RR.reconcile("", [])["failures"] == 0)

# ---- 1. observed_failures: the journal slice, deterministically -------------
JOURNAL = [
    {"ts": 100, "kind": "tool.result",
     "data": {"tool": "shell.exec", "ok": False, "exit_code": 1, "output": "boom: nope"}},
    {"ts": 101, "kind": "tool.result", "data": {"tool": "fs.read", "ok": True}},
    {"ts": 102, "kind": "tool.blocked",
     "data": {"tool": "shell.exec", "blocked": "repeat refused"}},
    {"ts": 103, "kind": "tool.result",
     "data": {"tool": "shell.exec", "ok": False, "exit_code": 1, "output": "boom: nope"}},
]
rows = RR.observed_failures(JOURNAL)
check("only failed tool results become rows (the ok=True call is dropped)",
      len(rows) == 2, rows)
check("an identical failure collapses to ONE row",
      sum(1 for r in rows if r["error"].startswith("boom")) == 1, rows)
check("the blocked call is a failure row", any(r["blocked"] for r in rows), rows)
check("since keeps only the turn's window",
      [r["error"][:4] for r in RR.observed_failures(JOURNAL, since=103)] == ["boom"]
      and len(RR.observed_failures(JOURNAL, since=102)) == 2)

# ---- 2. (a) failures + REMAINS 'nothing' -> they still surface --------------
NOTHING = "DONE: done.\n\n**REMAINS**\nnothing\n"
rec_a = RR.reconcile(NOTHING, rows)
check("(a) a 'nothing' close still leaves the observed failures MISSING",
      len(rec_a["missing"]) == 2 and not rec_a["reflected"], rec_a)
check("(a) the missing failures become REMAINS items the loop consumes",
      len(rec_a["items"]) == 2 and all("shell.exec" in i for i in rec_a["items"]),
      rec_a["items"])
check("(a) 'nothing' IS a real closing block (not a blind spot)",
      rec_a["closing_block"] is True and rec_a["blind_spot"] is False)

# ---- 3. (b) failures correctly cited -> unchanged, no duplicates ------------
CITED = ("I hit two failures.\n\n**VERIFIED**\n"
         "- shell.exec exited 1: boom: nope\n- shell.exec repeat call was refused\n\n"
         "**REMAINS**\nnothing\n")
rec_b = RR.reconcile(CITED, rows)
check("(b) cited failures are reflected (tool + a failure word)",
      len(rec_b["reflected"]) == 2 and not rec_b["missing"], rec_b)
check("(b) nothing is appended and no item is built", rec_b["items"] == [])
check("(b) a tool named WITHOUT a failure word is NOT read as a citation",
      RR.reconcile("**VERIFIED**\n- shell.exec ran fine\n\n**REMAINS**\nnothing\n",
                   rows)["missing"][0]["tool"] == "shell.exec")

# ---- 4. (c) a clean turn appends nothing -----------------------------------
rec_c = RR.reconcile(NOTHING, [])
check("(c) a clean turn: no failures, no items, no blind spot",
      rec_c["failures"] == 0 and rec_c["items"] == [] and rec_c["blind_spot"] is False)

# ---- 5. (d) missing closing block + failures -> blind spot + register -------
NOBLOCK = "DONE: I ran the shell commands and moved on.\n"
rec_d = RR.reconcile(NOBLOCK, rows)
check("(d) a missing closing block is the loop's blind spot",
      rec_d["closing_block"] is False and rec_d["blind_spot"] is True, rec_d)
check("has_block tells 'closed with nothing' from 'forgot to close'",
      RL.has_block(NOTHING) is True and RL.has_block(NOBLOCK) is False)
reg = AG.register_unreported_failures("sess-pin-blindspot", rec_d)
check("(d) the unreported failures are filed in the autodebug register",
      bool(reg) and os.path.exists(reg)
      and os.path.realpath(reg).startswith(os.path.realpath(paths.HOME_DIR)), reg)
check("(d) the register entry keeps the ONE format (frontmatter + occurrences)",
      bool(reg) and "occurrences:" in open(reg, encoding="utf-8").read()
      and "status: open" in open(reg, encoding="utf-8").read())
check("a record with NO missing failure files nothing",
      AG.register_unreported_failures("sess-clean", {"missing": []}) is None)

# ---- 6. the turn-close hook is wired ---------------------------------------
from longrun.core import httpapi  # noqa: E402

check("continue_remains_after_turn carries the turn window (`since`)",
      "since" in inspect.signature(httpapi.continue_remains_after_turn).parameters)
check("the reconcile helper is present and callable",
      callable(getattr(httpapi, "_reconcile_remains_failures", None)))

print("----")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
