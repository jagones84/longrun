#!/usr/bin/env python3
"""a391e8df4e3f (RED) — the policy report NAMES a shipped guardrail the live policy lost.

A per-tool/sub-tool `deny` (or `always_ask`) in the policy OVERLAY REPLACES the
shipped namespace list, so a stale snapshot silently drops every rule added since.
Live 2026-12-01: the operator's 12-rule `shell.exec.deny` snapshot shadowed the
shipped 17 and removed the `/proc/*/environ` token guard — `cat /proc/self/environ`
read the API token with `approvals.mode=full` and NOTHING named the loss.
`policy_report()` now derives `shadowed_rules` (shipped rule absent from the live
list). It is INFORMATIONAL: the operator may have deleted a default on purpose
(D-12), so it names the delta, it never restores.

Contract:
  A) live == shipped -> `shadowed_rules == []`;
  B) a shipped deny / always_ask rule missing from the live list is named;
  C) a rule only the live policy has is NOT shadowed;
  D) a shipped entry written as `{pattern, why}` is compared by its pattern.

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/a391e8df4e3f_policy_shadowed_rules.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1370-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _report(live_spec, shipped_map):
    oc, ot, ost = R.catalog, R.tool_spec, R.shipped_tools
    R.catalog = lambda *a, **k: [{"name": "shell.exec"}]
    R.tool_spec = lambda name, *a, **k: live_spec
    R.shipped_tools = lambda *a, **k: shipped_map
    try:
        return R.policy_report()
    finally:
        R.catalog, R.tool_spec, R.shipped_tools = oc, ot, ost


def _live(deny=None, always_ask=None):
    return {"name": "shell.exec", "deny": deny or [], "always_ask": always_ask or []}


SHIP = {"shell": {"deny": [r"\brm\b", r"/proc/[^\s]*/(environ|mem)\b", r"LONGRUN_TOKEN"],
                  "always_ask": [r"\bgit\b"]}}

# ---- A: identical live and shipped -----------------------------------------
rep = _report(_live(deny=[r"\brm\b", r"/proc/[^\s]*/(environ|mem)\b", r"LONGRUN_TOKEN"],
                    always_ask=[r"\bgit\b"]), SHIP)
check("A1 live == shipped -> no shadowed rule", rep.get("shadowed_rules") == [],
      str(rep.get("shadowed_rules")))

# ---- B: a shipped rule missing from the live policy is named ----------------
rep = _report(_live(deny=[r"\brm\b", r"LONGRUN_TOKEN"], always_ask=[r"\bgit\b"]), SHIP)
sh = rep.get("shadowed_rules") or []
check("B1 the missing shipped DENY rule is named",
      any(":deny:" in x and "environ" in x for x in sh), str(sh))

rep = _report(_live(deny=[r"\brm\b", r"/proc/[^\s]*/(environ|mem)\b", r"LONGRUN_TOKEN"],
                    always_ask=[]), SHIP)
sh = rep.get("shadowed_rules") or []
check("B2 the missing shipped ALWAYS_ASK rule is named",
      any(":always_ask:" in x and "git" in x for x in sh), str(sh))

# ---- C: a live-only rule is not shadowed -----------------------------------
rep = _report(_live(deny=[r"\brm\b", r"/proc/[^\s]*/(environ|mem)\b", r"LONGRUN_TOKEN", r"EXTRA"],
                    always_ask=[r"\bgit\b"]), SHIP)
check("C1 a live-only rule is not shadowed", rep.get("shadowed_rules") == [],
      str(rep.get("shadowed_rules")))

# ---- D: a shipped {pattern, why} entry is compared by its pattern -----------
SHIP_D = {"shell": {"deny": [{"pattern": r"\brm\b", "why": "root delete"}]}}
rep = _report(_live(deny=[r"\brm\b"]), SHIP_D)
check("D1 a dict shipped rule present live is not shadowed", rep.get("shadowed_rules") == [],
      str(rep.get("shadowed_rules")))
rep = _report(_live(deny=[]), SHIP_D)
check("D2 a dict shipped rule missing live IS shadowed",
      any("\\brm\\b" in x for x in (rep.get("shadowed_rules") or [])), str(rep.get("shadowed_rules")))

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
