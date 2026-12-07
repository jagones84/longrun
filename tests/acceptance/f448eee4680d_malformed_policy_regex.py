#!/usr/bin/env python3
"""f448eee4680d (RED) — a malformed tool-policy regex must never brick a tool or auto-approve.

Live 2026-11-29: the policy overlay (`data/tools.overlay.yaml`) carried an
unbalanced-paren `.env` DENY regex. `registry.match_patterns` treats a non-compiling
pattern as a match (JAG-431r4b fail-CLOSED), so EVERY `shell.exec` command was
denied for two days — even under `approvals.mode=full`. The SAME error behavior
made a malformed `auto_approve` pattern AUTO-APPROVE everything (the safe default
failing OPEN). One error direction cannot serve both callers.

Contract:
  A) `match_patterns` answers per caller: a broken pattern RESTRICTS for deny/always_ask
     (returns it) and is IGNORED for auto_approve (returns None);
  B) `classify` never returns "auto" on a broken auto_approve pattern;
  C) `_sanitize_policy_regexes` drops a non-compiling entry, keeps the valid ones,
     and removes an all-bad key (so the shipped rules are not replaced by empty);
  D) `save_config` does not persist a non-compiling pattern.

Deterministic, no model, no network, no server.
Run: python3 tests/acceptance/f448eee4680d_malformed_policy_regex.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1366-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R  # noqa: E402

results = []
BAD = "(?:^|[\s'\"]\\.env(unbalanced"     # unbalanced parenthesis


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# ---- A: match_patterns answers per caller ------------------------------------------
check("A1 a broken pattern RESTRICTS for deny (returns it)",
      R.match_patterns([BAD], "ls -la") == BAD, repr(R.match_patterns([BAD], "ls -la")))
check("A2 a broken pattern is IGNORED for auto_approve (returns None)",
      R.match_patterns([BAD], "ls -la", on_broken="ignore") is None,
      repr(R.match_patterns([BAD], "ls -la", on_broken="ignore")))
check("A3 a VALID pattern still matches", R.match_patterns([r"\bls\b"], "ls -la") == r"\bls\b",
      repr(R.match_patterns([r"\bls\b"], "ls -la")))

# ---- B: classify never auto-approves on a broken auto_approve pattern -------
spec = {"name": "shell.exec", "enabled": True, "approval": "required", "deny": [],
        "auto_approve": [BAD], "always_ask": [], "argument_filters": None,
        "rate_limit": None}
_orig = R.tool_spec
R.tool_spec = lambda name: spec
try:
    dec, why = R.classify("shell.exec", {"command": "ls -la"}, workspace=None)
finally:
    R.tool_spec = _orig
check("B1 a broken auto_approve pattern does NOT auto-approve", dec != "auto",
      "%s :: %s" % (dec, why))

# ---- C: sanitize a policy delta --------------------------------------------
ov = {"tools": {"shell.exec": {"deny": [r"\bok\b", BAD]}}}
R._sanitize_policy_regexes(ov)
check("C1 the non-compiling entry is dropped",
      BAD not in (ov["tools"]["shell.exec"]["deny"]),
      str(ov["tools"]["shell.exec"]["deny"]))
check("C2 the valid entry is kept",
      r"\bok\b" in (ov["tools"]["shell.exec"]["deny"]),
      str(ov["tools"]["shell.exec"]["deny"]))
ov2 = {"tools": {"shell.exec": {"auto_approve": [BAD]}}}
R._sanitize_policy_regexes(ov2)
check("C3 an all-bad list removes the KEY (shipped rules are not replaced by empty)",
      "auto_approve" not in ov2["tools"]["shell.exec"], str(ov2["tools"]["shell.exec"]))

# ---- D: save_config does not persist a broken pattern -----------------------
cfg = R.load_config()
cfg.setdefault("tools", {})["shell.exec"] = {"deny": [BAD]}
R.save_config(cfg)
overlay_path = os.path.join(TMP, "data", "tools.overlay.yaml")
txt = ""
if os.path.isfile(overlay_path):
    with open(overlay_path, encoding="utf-8") as f:
        txt = f.read()
check("D1 the broken pattern is NOT persisted to the overlay", BAD not in txt,
      txt[:200] if BAD in txt else "(absent)")

passed = sum(1 for r in results if r)
print("\nv1366: %d/%d" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
