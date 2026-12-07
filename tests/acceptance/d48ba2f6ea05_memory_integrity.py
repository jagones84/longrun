#!/usr/bin/env python3
"""d48ba2f6ea05 (IR-2) — the four memory-integrity analyzers reach the agent, read-only.

Integration audit IR-2: `memory/fact_ledger.py`, `read_boundary.py`,
`conflict_surface.py` and `rule_surface.py` were imported ONLY by `core/forge.py`
(their CLI verbs `memory ledger|boundary|conflicts|surface`, one JSON file each),
so the epoch-validated / disagreement-preserving / rules-first views never reached
a chat turn. They are PURE transforms (data in → verdict/text out), so the faithful
fix is an ADDITIVE read-only door, not a change to what any prompt injects:
`memory{action:"integrity", mode:…, payload:…}`.

Contract locked here:
  A) the registry advertises `memory.integrity` truthfully (canonical schema, field
     map, guidance, a declared read effect, and plan-lock read-only);
  B) each mode returns the analyzer's verdict: conflicts KEEPS every contradiction
     and REPORTS what a cap omitted; surface renders rules before facts and drops
     facts — never a rule — under budget; boundary refuses mixed epochs; ledger
     reports holds|violated (the I1 tombstone case);
  C) the action writes NOTHING (the store is unchanged).

Deterministic: temp stores, no model, no network, no server.
Run: python3 tests/acceptance/d48ba2f6ea05_memory_integrity.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1347-")
for key, path in (
        ("LONGRUN_DATA_DIR", os.path.join(TMP, "data")),
        ("LONGRUN_MEMORY_DIR", os.path.join(TMP, "memory")),
        ("LONGRUN_CONFIG_DIR", os.path.join(TMP, "config")),
        ("LONGRUN_SESSIONS_DIR", os.path.join(TMP, "sessions")),
        ("LONGRUN_DB", os.path.join(TMP, "events.db"))):
    os.environ[key] = path
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry                          # noqa: E402
from longrun.tools import tools                             # noqa: E402
from longrun.memory import memory as mem                    # noqa: E402

mem._vector_db = {}           # falsy -> keyword path; no embedder, no downloads
mem._writes_since_index = 0

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def call(mode, payload):
    return tools._memory({"action": "integrity", "mode": mode, "payload": payload}, "run-a")


# ---- A. the registry contract ----------------------------------------------
_canon = registry._CANONICAL_SCHEMAS.get("memory.integrity")
check("A1 memory.integrity is a canonical tool with only mode+payload, nothing required",
      _canon is not None and set(_canon["properties"]) == {"mode", "payload"}
      and _canon["required"] == [],
      (_canon or {}).get("properties"))
check("A2 it has an explicit field map and guidance (3fd4232fc175 invariant)",
      registry._SUBTOOL_FIELDS["memory"].get("integrity") == ["mode", "payload"]
      and bool(registry._SUBTOOL_GUIDANCE.get("memory.integrity")), "")
check("A3 it declares a READ effect and is plan-lock read-only",
      registry.TOOL_EFFECTS.get("memory.integrity") ==
      {"effect": "read", "idempotent": True, "reads": ["memory"]}
      and "memory.integrity" in registry.PLAN_READ_ONLY_TOOLS, "")

# ---- B1. conflicts keeps the contradiction, no winner ----------------------
_conf = call("conflicts", {"claims": [
    {"subject": "port", "relation": "is", "object": "8080", "source": "a"},
    {"subject": "port", "relation": "is", "object": "9090", "source": "b"}]})
check("B1 conflicts reports the disagreement with both values and their sources",
      _conf["ok"] and _conf["report"]["verdict"] == "conflicts-present"
      and _conf["report"]["total"] == 1
      and "8080 [a]" in _conf["stdout"] and "9090 [b]" in _conf["stdout"]
      and "choose" not in _conf["stdout"].lower(), _conf["stdout"])

# ---- B2. a cap is REPORTED, never silently dropped -------------------------
_capped = call("conflicts", {"claims": [
    {"subject": "a", "relation": "r", "object": "1"}, {"subject": "a", "relation": "r", "object": "2"},
    {"subject": "b", "relation": "r", "object": "1"}, {"subject": "b", "relation": "r", "object": "2"},
    {"subject": "c", "relation": "r", "object": "1"}, {"subject": "c", "relation": "r", "object": "2"}],
    "cap": 1})
check("B2 the cap omits visibly (omitted counted and stated)",
      _capped["report"]["total"] == 3 and _capped["report"]["omitted"] == 2
      and "2 further conflict(s) omitted by the cap" in _capped["stdout"],
      (_capped["report"]["total"], _capped["report"]["omitted"]))

# ---- B3/B4. surface: rules first, and budget drops facts not rules ---------
_surf = call("surface", {"hits": [
    {"text": "the port is 8080", "source": "f1"},
    {"text": "always run the tests before committing", "source": "r1"}]})
check("B3 surface puts the rule before the fact",
      _surf["report"]["counts"] == {"rules": 1, "patterns": 0, "facts": 1, "dropped": 0}
      and _surf["stdout"].index("always run the tests") < _surf["stdout"].index("the port is 8080"),
      _surf["report"]["counts"])
_budgeted = call("surface", {"hits": [
    {"text": "always run the tests before committing", "source": "r1"},
    {"text": "a long fact " * 40, "source": "f1"}], "budget": 30})
check("B4 under budget the facts are dropped and the rule survives",
      _budgeted["report"]["counts"]["rules"] == 1
      and _budgeted["report"]["counts"]["dropped"] >= 1
      and "always run the tests before committing" in _budgeted["stdout"],
      _budgeted["report"]["counts"])

# ---- B5/B6. boundary: one epoch or a refusal -------------------------------
_mixed = call("boundary", {"reads": [{"key": "k", "epoch": 1}, {"key": "j", "epoch": 2}]})
check("B5 mixed epochs are refused, never served",
      not _mixed["ok"] and _mixed["report"]["consistent"] is False
      and _mixed["report"]["reason"] == "mixed-epochs"
      and _mixed["report"]["action"] == "retry", _mixed["report"])
_same = call("boundary", {"reads": [{"key": "k", "epoch": 1}, {"key": "j", "epoch": 1}]})
check("B6 one epoch is served",
      _same["ok"] and _same["report"]["consistent"] is True
      and _same["report"]["action"] == "serve", _same["report"])

# ---- B7. ledger: holds vs the I1 tombstone case ----------------------------
_holds = call("ledger", {"claims": [{"key": "p", "value": "1", "trust": 1, "ts": 1}],
                         "queries": ["p"]})
check("B7a a clean claim set HOLDS and answers the query",
      _holds["ok"] and _holds["report"]["verify"]["verdict"] == "holds"
      and _holds["report"]["evidence"]["p"]["value"] == "1", _holds["report"]["verify"])
_tomb = call("ledger", {"claims": [{"key": "p", "value": "1"}], "forgets": ["p"]})
check("B7b an open tombstone VIOLATES I1 and the fact no longer resolves",
      not _tomb["ok"] and _tomb["report"]["verify"]["verdict"] == "violated"
      and any(p["invariant"] == "I1" for p in _tomb["report"]["verify"]["problems"])
      and _tomb["report"]["evidence"] == {}, _tomb["report"]["verify"])

# ---- C. it writes nothing --------------------------------------------------
_before = mem.stats()["total"]
call("ledger", {"claims": [{"key": "ghost", "value": "never-stored"}]})
check("C the analyzer stores NOTHING (the memory total is unchanged)",
      mem.stats()["total"] == _before, (mem.stats()["total"], _before))

print("---")
passed = sum(results)
print("d48ba2f6ea05: %d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
