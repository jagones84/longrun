#!/usr/bin/env python3
"""d358eb64c25d — every shipped never-fired DENY guardrail names its test (INV-9's bar).

`policy_report()` splits never-fired rules into `never_fired_proof` (a test
proves it) and `never_fired_unproven` (the residue the operator must audit).
4016c2efc9f8/7af14fe34f48 proved the store family; the remaining never-fired DENY rules (the
`.env`/store fs verbs, the destructive shell classes and the sealed-judge reader)
were still reported unproven on a build with no matching traffic. This gives each
the `proof:` of the test that drives its real door, so a FRESH install has no
unproven DENY rule.

Note: `always_ask` rules cannot carry a `proof` (the report reads `deny_proof`
only for `kind == "deny"`), so a never-fired `always_ask` rule stays in the
residue by design — this pins the DENY half.

Contract:
  A  no shipped never-fired DENY rule is left in `never_fired_unproven`;
  B  the destructive / `.env` / store / heldout rules are in `never_fired_proof`,
     each mapped to the test that exercises it;
  C  every proof id RESOLVES (no dangling) — a8bf7670167c holds.

Deterministic: temp dirs, no shell executed, no model, no server.
Run: python3 tests/acceptance/d358eb64c25d_deny_guardrail_proofs.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1426-")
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

check("A no shipped never-fired DENY rule is left unproven",
      [k for k in unproven if ":deny:" in k] == [],
      [k for k in unproven if ":deny:" in k])

# The test that exercises a rule appears as the value of its `deny:...` key.
USED = sorted(set(proofs.values()))
for want in ("27012381a7ad_deny_root_delete_and_proc_environ",   # mkfs/dd/fork-bomb/token
             "30cd9dc25f00_deny_root_system_dirs",              # rm -rf / + system dirs
             "f36dc8cfc8f1_env_denied_by_name",                 # the shell .env rule
             "92efbdba4660_fs_door_deny_single_truth",          # fs.read .env
             "d03cdd488101_fs_write_deny",                      # fs.write .env
             "ddf4f608d516_trace_store_deny",                   # the data/ store (fs verbs)
             "c9acf15a5b30_trace_store_shell_deny"):            # the sealed-judge reader
    check("B a rule is proven by %s" % want, want in USED, USED)

check("C every proof still resolves (no dangling)",
      rep.get("proof_unresolved") == [], rep.get("proof_unresolved"))

print("\n---\nv1426: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
