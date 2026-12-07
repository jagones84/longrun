#!/usr/bin/env python3
"""c53be88e03e4 — `/api/self` (`forge.py self`) must show the harness's own FRICTION.

The failure register — the harness's self-diagnosis, ranked by UNRECOVERED waste
— was readable in the WebUI and through the `self {action:"failures"}` TOOL, but
the `/api/self` route (`self_knowledge()`, the operator's daily `forge.py self`)
never carried it. So the terminal could not say WHAT the harness keeps failing at,
only a bare tool call could.

Fix: `self_knowledge()` adds a COMPACT `failures` block — the register's corpus
size, the top 5 rows and the capped `failure_lines`. ROUTE-ONLY: the agent's
`self.info` (`tools._self`, action=info) is untouched, so the model's context is
NOT bloated (the register is a diagnostic, not prompt material).

Deterministic: `selfevolve.failure_candidates` is stubbed with a known register.
Run: python3 tests/acceptance/c53be88e03e4_self_route_carries_failures.py
"""

import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1436-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"   # no MCP/network boot — the battery's own promise
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import skills_miner as SE      # noqa: E402
from longrun.agent import agent as AG          # noqa: E402
from longrun.tools import tools as T           # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


FAKE = {"runs": 4, "sessions": 7, "since": None, "classes": [],
        "issues": [{"id": "i%d" % n, "tool": "shell.exec", "family": "nonzero-exit",
                    "severity": "error", "count": n, "recovery_rate": 0.5,
                    "check": "192aa5d8d385", "action": "read stderr and correct the command",
                    "from_sessions": n, "from_runs": 0}
                   for n in range(1, 9)],
        "checks": {"total": 1, "with_check": 1, "without_check": 0}}

_calls = {"n": 0}


def _fake(**kw):
    _calls["n"] += 1
    return FAKE


_real = SE.failure_candidates
SE.failure_candidates = _fake
try:
    info = AG.self_knowledge()
finally:
    SE.failure_candidates = _real

check("A0 the register source was consulted", _calls["n"] >= 1, _calls["n"])
check("A1 /api/self carries a `failures` block", "failures" in info, sorted(info.keys()))
_f = info.get("failures") or {}
_top = _f.get("top")
check("A2 top is the register's top-N (<=5), each row complete",
      isinstance(_top, list) and len(_top) == 5 and all(
          set(("id", "tool", "family", "severity", "count", "recovery_rate",
               "check", "action")) <= set(r) for r in _top),
      len(_top) if isinstance(_top, list) else _top)
check("A3 the corpus size is carried", _f.get("sessions") == 7 and _f.get("runs") == 4,
      (_f.get("sessions"), _f.get("runs")))
_lines = _f.get("lines")
check("A4 the human line form is carried and capped (<=5)",
      isinstance(_lines, list) and 0 < len(_lines) <= 5, len(_lines) if isinstance(_lines, list) else _lines)
check("A5 the AGENT's self.info is NOT bloated with the register",
      "failures" not in T.self_tool({"action": "info"}, None))
check("A6 name/version/policy are still present (additive)",
      all(k in info for k in ("name", "version", "policy")))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
