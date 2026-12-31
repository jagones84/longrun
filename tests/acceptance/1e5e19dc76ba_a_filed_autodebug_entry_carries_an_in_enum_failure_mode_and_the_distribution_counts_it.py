#!/usr/bin/env python3
"""1e5e19dc76ba — a filed autodebug entry carries an in-enum failure_mode

WHY: the register carried only a free-text `category` (default "harness", stamped
by `agent._register_autodebug_crossing`), so its entries could not be COUNTED by
the KIND of failure they are — the janitor triaged by severity x occurrences, with
no view of the dominant failure modes. This pin locks the CLASSIFY axis
(MAST-inspired, arXiv:2503.13657): the harness stamps a structured, in-enum
`failure_mode:` + `failure_mode_source: deterministic` when it files a
mechanically-observed crossing, and the register READ counts them
(`failure_mode_distribution`).

Deterministic: temp data home, no model, no server, no network.
Run: python3 tests/acceptance/1e5e19dc76ba_*.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-autodebug-mode-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
HOME_TMP = os.path.join(TMP, "home")
os.makedirs(HOME_TMP, exist_ok=True)
os.environ["LONGRUN_DATA_HOME"] = HOME_TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}
from longrun.agent import agent as AG  # noqa: E402
from longrun.harness.checks import autodebug_register as R  # noqa: E402

REG = os.path.join(HOME_TMP, "autodebug")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- file the entries through the harness's OWN lanes ----------------------
AG._repeat_record({"id": "s-mode"}, "agent.list", 5, "single")            # step_repetition
AG._register_failed_repeat_autodebug("s-mode", "shell.exec", "sig|err", 3)  # tool_error
AG._register_read_loop_autodebug("s-mode", "/x/ARCHITECTURE.md", 4)         # step_repetition

scanned = R.scan(REG)
ents = scanned["entries"]
check("A1 the harness filed open entries", len(ents) >= 3, len(ents))
check("A2 every filed entry carries a failure_mode INSIDE the fixed enum",
      bool(ents) and all(e["failure_mode"] in R.FAILURE_MODES for e in ents),
      [e["failure_mode"] for e in ents])
check("A3 the source is stamped deterministic",
      bool(ents) and all(e["failure_mode_source"] == "deterministic" for e in ents),
      [e["failure_mode_source"] for e in ents])
check("A4 the repeat lanes map to the obvious modes",
      {e["failure_mode"] for e in ents} <= {"step_repetition", "tool_error"},
      sorted({e["failure_mode"] for e in ents}))

# The FIELD is on disk (frontmatter), not only in the parsed dict.
raw = ""
for n in sorted(os.listdir(REG)):
    with open(os.path.join(REG, n), encoding="utf-8") as fh:
        raw += fh.read()
check("A5 the raw frontmatter carries failure_mode + its source",
      "failure_mode: step_repetition" in raw or "failure_mode: tool_error" in raw,
      raw[:200])

# ---- the READ counts the distribution --------------------------------------
rep = R.report(ents)
dist = (rep.get("failure_modes") or {}).get("counts") or {}
check("B1 the distribution counts the filed modes",
      dist.get("step_repetition", 0) >= 1 and dist.get("tool_error", 0) >= 1, dist)
check("B2 the dominant modes are surfaced",
      bool((rep.get("failure_modes") or {}).get("dominant")),
      rep.get("failure_modes"))
check("B3 the card names the distribution",
      "failure modes:" in R.render(rep), R.render(rep)[-200:])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
