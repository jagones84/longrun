#!/usr/bin/env python3
"""903880d4ab55 (RED) — the policy report NAMES a guardrail regex that does not compile.

Live 2026-11-29: an unbalanced-paren `.env` DENY regex sat in the policy overlay
and `registry.match_patterns` failed CLOSED on it, so every `shell.exec` command was denied
for two days (f448eee4680d). Nothing in the operator's Permissions view named the broken
rule, so it was invisible until a tool call failed. `policy_report()` derives
`never_fired` from the config; it now also derives `invalid_rules` — the
`tool:kind:pattern` of every deny/always_ask/auto_approve regex that cannot compile
(deny/always_ask fail closed, auto_approve fails open).

Contract:
  A) a clean policy reports `invalid_rules == []`;
  B) a broken deny / always_ask / auto_approve is named in `invalid_rules`;
  C) an auto_approve pattern is NOT added to the firing `configured_rules` (its
     firings are not in the hit ledger, so counting it would strand every
     auto-approve rule in `never_fired`).

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/903880d4ab55_policy_invalid_regex_report.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1367-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R  # noqa: E402

results = []
BAD = "(?:unbalanced"                     # unbalanced parenthesis


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def _report(spec):
    """Run policy_report() with `catalog`/`tool_spec` faked to one spec."""
    oc, ot = R.catalog, R.tool_spec
    R.catalog = lambda *a, **k: [{"name": "shell.exec"}]
    R.tool_spec = lambda name, *a, **k: spec
    try:
        return R.policy_report()
    finally:
        R.catalog, R.tool_spec = oc, ot


def _spec(deny=None, always_ask=None, auto_approve=None):
    return {"name": "shell.exec", "deny": deny or [], "always_ask": always_ask or [],
            "auto_approve": auto_approve or []}


# ---- A: a clean policy has no invalid rule ---------------------------------
rep = _report(_spec(deny=[r"\brm\b"], auto_approve=[r"^cat\b"]))
check("A1 a clean policy reports no invalid rule", rep.get("invalid_rules") == [],
      str(rep.get("invalid_rules")))

# ---- B: each guardrail kind is compile-checked -----------------------------
rep = _report(_spec(deny=[r"\bok\b", BAD]))
inv = rep.get("invalid_rules") or []
check("B1 a broken DENY is named", any(":deny:" in x and BAD in x for x in inv), str(inv))

rep = _report(_spec(always_ask=[BAD]))
inv = rep.get("invalid_rules") or []
check("B2 a broken ALWAYS_ASK is named", any(":always_ask:" in x and BAD in x for x in inv), str(inv))

rep = _report(_spec(auto_approve=[BAD]))
inv = rep.get("invalid_rules") or []
check("B3 a broken AUTO_APPROVE is named", any(":auto_approve:" in x and BAD in x for x in inv), str(inv))

# ---- C: auto_approve is NOT a firing-configured rule -----------------------
rep = _report(_spec(deny=[r"\bok\b"], auto_approve=[r"^cat\b"]))
check("C1 configured_rules counts only deny/always_ask (1 here)", rep.get("configured_rules") == 1,
      "configured=%r" % rep.get("configured_rules"))
never = rep.get("never_fired") or []
check("C2 a valid auto_approve pattern is NOT stranded in never_fired",
      not any(":auto_approve:" in x for x in never), str(never))

passed = sum(1 for r in results if r)
print("\nv1367: %d/%d" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
