#!/usr/bin/env python3
"""2cdd33caa115 — a SHIPPED guardrail brake absent from the live policy is surfaced.

An overlay REPLACES a list (`registry.py`: the operator's delta wins), so an overlay
that empties `always_ask`/`deny` silently drops a shipped safety rule. Measured live
2026-12-02: `git.run: always_ask: []` in `tools.overlay.yaml` disabled the `git push`
/ `--output` brakes — `classify('git.run', {'args': 'push'})` answered `auto` instead
of `required` (silent in `approvals.mode=full`). This pins `guardrails_issues()`: a
WARNING whenever a shipped deny/always_ask rule is absent live, so a disabled brake
cannot hide.

Deterministic: temp data dir + a temp overlay, no model, no server, no network.
Run: python3 tests/acceptance/2cdd33caa115_shadowed_brake_guard.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1493-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import diagnostics as D                    # noqa: E402
from longrun.tools import registry as REG                    # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A) with no overlay, nothing is shadowed --------------------------------
check("A1 no overlay → no guardrails issue", D.guardrails_issues() == [],
      D.guardrails_issues())

# ---- B) an overlay that EMPTIES a shipped brake is surfaced -----------------
assert REG.OVERLAY_YAML.startswith(TMP), ("overlay must live in the temp dir", REG.OVERLAY_YAML)
with open(REG.OVERLAY_YAML, "w", encoding="utf-8") as f:
    f.write("tools:\n  git.run:\n    always_ask: []\n")
REG.load_config(reload=True)      # the cache is stale after a direct file write

_shadowed = REG.policy_report().get("shadowed_rules") or []
check("B0 the emptied list really shadows the shipped brakes (>=1)", len(_shadowed) >= 1, _shadowed)

iss = D.guardrails_issues()
check("B1 exactly one guardrails issue", len(iss) == 1, iss)
check("B2 its code + severity are the actionable ones",
      iss and iss[0].get("code") == "guardrails.shadowed_rule"
      and iss[0].get("severity") == "warning",
      (iss[0].get("code"), iss[0].get("severity")) if iss else None)
check("B3 it names the dropped brake (push)",
      iss and "push" in iss[0].get("message", "") and "git.run" in iss[0].get("message", ""),
      (iss[0].get("message", "")[:140] if iss else ""))

# ---- C) removing the override clears the warning ----------------------------
os.remove(REG.OVERLAY_YAML)
REG.load_config(reload=True)
check("C1 dropping the override clears the warning", D.guardrails_issues() == [],
      D.guardrails_issues())

# ---- D) the surfaces carry it ----------------------------------------------
_src = open(os.path.join(REPO, "src/longrun/core/diagnostics.py"), encoding="utf-8").read()
check("D1 diagnostics defines guardrails_issues", "def guardrails_issues(" in _src)
check("D2 collect() runs it", '("guardrails", guardrails_issues)' in _src)

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
