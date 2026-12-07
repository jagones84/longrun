#!/usr/bin/env python3
"""4c67dcdaed0e — an `always_ask` guardrail can carry a `proof`, like a deny rule.

`policy_report()` splits never-fired rules into `never_fired_proof` (a test
proves it) and `never_fired_unproven` (the residue the operator must audit) — but
it read `deny_proof` ONLY for `kind == "deny"`, and `tool_spec` normalised only
`deny`. So an `always_ask` rule (an operator brake that survives `mode=full`, e.g.
`git push` / `git diff --output`) could never be proven: a fresh install reported
the two shipped `git.run` always_ask rules as unproven for ever.

Fix: `tool_spec` normalises `always_ask` the same way (`always_ask_why` /
`always_ask_proof`) and the report reads the always_ask proof. The two shipped
`git.run` rules then name their test, and a fresh install has NO unproven rule at
all (deny or always_ask).

Contract:
  A  no shipped never-fired rule — deny OR always_ask — is left unproven;
  B  the two `git.run` always_ask rules are in `never_fired_proof`, mapped to the
     test that exercises each;
  C  an `always_ask` rule WITHOUT a proof still lands in `never_fired_unproven`
     (the mechanism is a proof, not a blanket pass);
  D  `proof_unresolved` is empty (no dangling).

Deterministic: temp dirs, no shell executed, no model, no server.
Run: python3 tests/acceptance/4c67dcdaed0e_always_ask_proofs.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1427-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                 # noqa: E402,F401
from longrun.tools import registry              # noqa: E402

registry._external_tools = lambda: {}

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:220]) if detail else ""))


rep = registry.policy_report()
proofs = rep.get("never_fired_proof") or {}
unproven = rep.get("never_fired_unproven") or []

check("A no shipped never-fired rule is left unproven", unproven == [], unproven)
check("B1 git push is proven",
      proofs.get(r"git.run:always_ask:^push(\s|$)") == "640cd0e59c63_git_push_allowed",
      {k: v for k, v in proofs.items() if "always_ask" in k})
check("B2 git --output is proven",
      proofs.get(r"git.run:always_ask:^(log|diff|show)\b.*--output")
      == "50ec26867741_git_readonly_autapprove",
      {k: v for k, v in proofs.items() if "always_ask" in k})

# C — a hand-made always_ask rule WITHOUT a proof is still unproven.
_CFG = registry.load_config
registry.load_config = lambda reload=False: {
    "tools": {"shell.exec": {"enabled": True, "approval": "auto",
                             "always_ask": [r"^PUSH-NO-PROOF(\s|$)"]}},
    "approvals": {"mode": "normal"}}
rep2 = registry.policy_report()
registry.load_config = _CFG
check("C an always_ask rule without a proof stays unproven",
      "shell.exec:always_ask:" + r"^PUSH-NO-PROOF(\s|$)" in (rep2.get("never_fired_unproven") or []),
      rep2.get("never_fired_unproven"))

check("D no shipped proof is dangling", rep.get("proof_unresolved") == [],
      rep.get("proof_unresolved"))

print("\n---\nv1427: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
