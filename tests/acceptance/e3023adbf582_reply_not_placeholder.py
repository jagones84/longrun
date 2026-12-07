#!/usr/bin/env python3
"""e3023adbf582 — the harness placeholder is never a reply: a job result is the teammate's
real answer, not `REDACTED_DSML` (2026-12-01).

Live bug hunt (job J56): A8 dispatched to A9; A9's real answer was the single word
`NINE-OK`, but the job's recorded `runs.A9.result` and the message delivered back to
A8 were the 62-char harness token
`"[the model's native tool-call markup — removed by the harness]"`.

Cause: `redact_dsml` writes that token where native tool-call markup was stripped.
The token is NOT markup, so `stores._starts_work` counted it as PROSE; with
`longest=True` (what `jobs._best_reply` uses) `max(contents, key=len)` picked the
62-char token over the 7-char real answer — INDEPENDENT of order.

The rule this pins: the placeholder is the harness talking, never the model's reply.
It is excluded exactly where markup is excluded, in BOTH selection branches and in
the no-prose fallback (an all-placeholder turn has NO reply, `""` says so).

Deterministic, no model, no server. Run: python3 tests/acceptance/e3023adbf582_reply_not_placeholder.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-1448-")
for k, v in {
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
}.items():
    os.environ[k] = v
for d in ("sessions", "graphs", "cfg"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import textkit as TK                  # noqa: E402
from longrun.memory import stores                      # noqa: E402
from longrun.orchestrate import jobs as J              # noqa: E402
from longrun.core import server as _server             # noqa: E402  (first: breaks the agent<->server cycle)
from longrun.agent import agent as A                   # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


PH = TK.REDACTED_DSML
DSML = ('<｜｜DSML｜｜ invoke name="fs.read">\n'
        '</｜｜DSML｜｜ invoke>')
PLAN = ("Plan recorded.\n"
        "- **A9**: reply with the single word NINE-OK.\n")
REPLY = "NINE-OK"

# ---- A) the placeholder identity + the helper ------------------------------
check("A1 the placeholder has ONE owner (textkit.REDACTED_DSML)",
      "REDACTED_DSML = " in read("src", "longrun", "util/textkit.py"))
check("A2 the placeholder is NOT markup (it is the redacted residue)",
      not TK.is_tool_markup(PH) and not TK.is_dsml(PH))
check("A3 stores owns the predicate", callable(getattr(stores, "_is_placeholder", None)))
check("A4 the predicate sees the placeholder", stores._is_placeholder(PH))
check("A5 the predicate leaves prose alone", not stores._is_placeholder(REPLY))
check("A6 the predicate leaves markup to the other owner (not the placeholder)",
      not stores._is_placeholder(DSML))

# ---- B) reply selection: the real answer wins over the placeholder ----------
LONG_FIRST = [{"role": "user", "content": "reply NINE-OK"},
              {"role": "assistant", "content": PH},
              {"role": "assistant", "content": REPLY}]
SHORT_FIRST = [{"role": "user", "content": "reply NINE-OK"},
               {"role": "assistant", "content": REPLY},
               {"role": "assistant", "content": PH}]
check("B1 placeholder BEFORE the answer -> the answer (longest)",
      stores.turn_reply(LONG_FIRST, longest=True) == REPLY,
      repr(stores.turn_reply(LONG_FIRST, longest=True)))
check("B2 the answer stays when the placeholder is LAST (longest)",
      stores.turn_reply(SHORT_FIRST, longest=True) == REPLY,
      repr(stores.turn_reply(SHORT_FIRST, longest=True)))
check("B3 the plain reader skips a trailing placeholder too",
      stores.turn_reply(SHORT_FIRST) == REPLY,
      repr(stores.turn_reply(SHORT_FIRST)))
check("B4 a turn that is ONLY the placeholder has NO reply (never the token)",
      stores.turn_reply([{"role": "assistant", "content": PH}]) == "")
check("B5 the same with a leading user message",
      stores.turn_reply([{"role": "user", "content": "go"},
                         {"role": "assistant", "content": PH}], longest=True) == "")

# ---- C) the two consumers that read through turn_reply ---------------------
check("C1 jobs._best_reply returns the teammate's real answer",
      J.JobRegistry._best_reply(LONG_FIRST) == REPLY,
      repr(J.JobRegistry._best_reply(LONG_FIRST)))
check("C2 _best_reply of an all-placeholder turn is empty, not the token",
      J.JobRegistry._best_reply([{"role": "assistant", "content": PH}]) == "")

# ---- D) no regression: markup still excluded, finish summary still wins -----
check("D1 a turn of markup only still has NO reply (f5cb29499703 contract)",
      stores.turn_reply([{"role": "assistant", "content": DSML}]) == "")
check("D2 markup still counts as work, not prose",
      stores._starts_work(DSML) and not stores._starts_work(PH))
check("D3 a finish summary still wins over a trailing placeholder",
      stores.turn_reply([{"role": "assistant",
                          "content": '{"action":"finish","summary":"the real result"}'},
                         {"role": "assistant", "content": PH}]) == "the real result")
check("D4 a bare finish envelope is still shown (b613de8fd5ff contract)",
      stores.turn_reply([{"role": "assistant", "content": '{"action":"finish"}'}])
      == '{"action":"finish"}')
check("D5 ordinary prose is untouched",
      stores.turn_reply([{"role": "assistant", "content": PLAN}], longest=True) == PLAN.strip())

# ---- source locks ----------------------------------------------------------
src = read("src", "longrun", "memory", "stores.py")
check("E1 the placeholder predicate lives in the reply layer",
      "def _is_placeholder(content)" in src)
check("E2 both selection branches exclude the placeholder",
      src.count('and not _is_placeholder(m.get("content"))') == 2,
      src.count('and not _is_placeholder(m.get("content"))'))
check("E3 the no-prose fallback drops it too",
      "not _is_placeholder(c)" in src)

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
