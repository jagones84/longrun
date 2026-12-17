#!/usr/bin/env python3
"""177ed1048ead — an ALLOW-list ADD citing a HARD-DENY rule is refused (it can
never reach the call), and a longer allow list reads as PERMITTING more, never as
"blocking more".

Measured live 2026-12-18 (the operator's inbox, six autocreated cards): every one
proposed `shell.exec.auto_approve` — add 1 rule — while its own reason recorded
"the … deny rule is load-bearing … it also refused a read-only directory listing".
The card's own line read:

    adds 1 rule(s) that block MORE calls (20 → 21) and does NOT fix the blocked
    input — deny it

TWO defects in that one card:
  * POLARITY INVERSION — `auto_approve` is an ALLOW list, so a longer list PERMITS
    more, it does not block more; `delta_impact` read every list as a block list;
  * a NO-OP PROPOSAL — a hard-deny is resolved BEFORE the allow-list (`classify`),
    so an `auto_approve` ADD cannot relieve a deny refusal: the deny rule stays
    live and still refuses the call.

Deterministic: no server, no network, no live model.

Run: python3 tests/acceptance/177ed1048ead_an_allow_list_add_whose_reason_cites_a_hard_deny_rule_is_refused_and_a_longer_auto_approve_list_reads_as_permitting_more.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-allow-add-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_OPTIMIZER_LOG"] = os.path.join(TMP, "optimizer_runs.jsonl")
os.makedirs(os.environ["LONGRUN_RUNS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry          # noqa: E402
from longrun.tools import approvals         # noqa: E402
from longrun.evolve import optimizer        # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# The six cards' exact shape, reproduced (the heldout-store card).
_CARD = {
    "target": "shell.exec", "field": "auto_approve",
    "add": ["^cd\\s+[^\\n]*&&\\s*ls\\s+-la\\s+[^\\n]*\\.longrun/data/heldout(/|\\s|$)"],
    "remove": [],
    "reason": ("The heldout-store deny rule is load-bearing (it stops the agent reading "
               "held-out evaluation data), but it also refused a read-only directory "
               "listing the agent issued. The deny rule stays intact for any actual read."),
}

# ---- A) the ALLOW-list ADD citing a hard-deny rule is REFUSED --------------
_A = registry.delta_error(_CARD)
check("A1 a hard-deny-citing `auto_approve` add-only delta is REFUSED", bool(_A), repr(_A))
check("A2 the refusal names the mechanism (resolved BEFORE the allow-list)",
      "BEFORE the allow-list" in _A, _A)
check("A3 the shared predicate agrees",
      registry.allow_add_hard_deny_cite(_CARD) is not None,
      registry.allow_add_hard_deny_cite(_CARD))

# ---- B) the mirror image (a LEGITIMATE auto_approve add) still passes ------
# Card 6's shape: the friction is a `required` fall-through (no deny named), so an
# auto_approve add CAN relieve it — the fix must not become a ban on allow edits.
_LEGIT = {
    "target": "shell.exec", "field": "auto_approve",
    "add": ["^\\s*timeout\\s+[0-9]+\\s+bash\\s+tests/battery\\.sh(\\s|$)"],
    "remove": [],
    "reason": ("The command begins with `timeout` rather than `bash`, so it matches "
               "none of the auto_approve prefixes and falls through to approval=required."),
}
check("B1 a `required`-fall-through auto_approve add is NOT refused",
      registry.delta_error(_LEGIT) == "", registry.delta_error(_LEGIT))
check("B2 the shared predicate leaves it alone",
      registry.allow_add_hard_deny_cite(_LEGIT) is None,
      registry.allow_add_hard_deny_cite(_LEGIT))

# B3: a bare `denied`/`refused` is NOT the signal (an allow_hosts add fixes exactly
# that), so only the NAMED deny rule fires.
_REQUIRED = {
    "target": "http", "field": "allow_hosts", "add": ["example.org"], "remove": [],
    "reason": "the fetch was refused because the host is not in allow_hosts",
}
check("B3 a bare `refused` (not a named deny) is not a no-op signal",
      registry.allow_add_hard_deny_cite(_REQUIRED) is None,
      registry.allow_add_hard_deny_cite(_REQUIRED))

# ---- C) every ALLOW field is covered; a REMOVE-bearing delta is judged on merits
for _f in ("auto_approve", "roots", "allow_hosts"):
    _d = {"target": "shell.exec", "field": _f, "add": ["^x$"], "remove": [],
          "reason": "the deny rule refused the call"}
    check("C1 `%s` add citing a deny rule is refused" % _f,
          registry.allow_add_hard_deny_cite(_d) is not None, _f)
_WITH_REMOVE = {"target": "shell.exec", "field": "auto_approve", "add": ["^x$"],
                "remove": ["^y$"], "reason": "the deny rule refused the call"}
check("C2 a remove-bearing allow delta is NOT refused by the shape rule",
      registry.allow_add_hard_deny_cite(_WITH_REMOVE) is None,
      registry.allow_add_hard_deny_cite(_WITH_REMOVE))

# ---- D) POLARITY: a longer allow list PERMITS more (never "blocks more") ----
# D-pub: the polarity constant is PUBLIC — the optimizer reads it cross-module, so a
# private name would trip check.sh encaps (5 → 6 > baseline).
check("Dpub1 the polarity constant is exported under a PUBLIC name",
      hasattr(registry, "ALLOW_LIST_FIELDS")
      and tuple(registry.ALLOW_LIST_FIELDS) == ("auto_approve", "roots", "allow_hosts"),
      getattr(registry, "ALLOW_LIST_FIELDS", None))
check("Dpub2 the private spelling is gone (no cross-module reach)",
      not hasattr(registry, "_ALLOW_LIST_FIELDS"))
_imp = registry.delta_impact(_LEGIT)
check("D0 the impact is computable (ok=True)", _imp.get("ok") is True, _imp.get("error"))
check("D1 an `auto_approve` add is NOT reported as blocking more",
      _imp.get("blocks_more") is False, _imp.get("blocks_more"))
check("D2 it is reported as UNBLOCKING (permitting) more",
      _imp.get("unblocks") is True, _imp.get("unblocks"))
check("D3 the ONE line says 'permitting … more', never 'block MORE calls'",
      "permitting" in _imp["summary"] and "block MORE" not in _imp["summary"],
      _imp["summary"])
check("D4 the ONE line never tells the operator to deny it",
      "deny it" not in _imp["summary"], _imp["summary"])

# D5: the BLOCK-list polarity is unchanged (regression guard).
_DENY_ADD = {"target": "shell.exec", "field": "deny", "add": ["^\\s*rm\\s+-rf\\s+/"],
             "remove": [], "reason": "the agent attempted a malicious root delete"}
_di = registry.delta_impact(_DENY_ADD)
check("D5 a `deny` add still blocks more", _di.get("blocks_more") is True, _di.get("blocks_more"))
check("D6 its line still says it blocks more and unblocks nothing",
      "block" in _di["summary"] and "unblocks nothing" in _di["summary"], _di["summary"])

# ---- E) the inbox row (what the operator clicks) is BLOCKED ---------------
_view = approvals._improvement_view({
    "id": "allow-noop", "scope": "registry", "status": "pending",
    "content": "shell.exec.auto_approve: add 1 rule", "reason": _CARD["reason"],
    "delta": _CARD})
check("E1 the stored card is BLOCKED (cannot be applied)",
      _view.get("can_approve") is False, _view.get("blocked_reason"))
check("E2 its ONE line states the refusal, not the inverted verdict",
      "BEFORE the allow-list" in str((_view.get("impact") or {}).get("summary") or ""),
      (_view.get("impact") or {}).get("summary"))

# ---- F) the EVIDENCE half: a recorded DENY firing the add matches ----------
# No prose at all — only the ledger. The add pattern matches a call the deny fired on.
_HITS = {"firings": {
    "shell.exec:deny:heldout": {"samples": ["ls -la /home/o/.longrun/data/heldout/ 2>&1 | head -20"]}}}
_e = optimizer._allow_add_unreachable(
    {"target": "shell.exec", "field": "auto_approve", "add": ["heldout"], "remove": []}, _HITS)
check("F1 an allow add matching a recorded deny firing is flagged", _e is not None, _e)
check("F2 the flag names the matched pattern and sample",
      _e and _e.get("pattern") == "heldout" and "heldout" in _e.get("sample", ""), _e)
check("F3 no recorded deny firing = no refusal",
      optimizer._allow_add_unreachable(_LEGIT, _HITS) is None)
check("F4 a `deny`-field delta is out of this predicate's scope",
      optimizer._allow_add_unreachable({"target": "shell.exec", "field": "deny",
                                        "add": ["heldout"], "remove": []}, _HITS) is None)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
