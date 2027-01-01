#!/usr/bin/env python3
"""7af14fe34f48 — the store-deny guardrails carry the `proof:` that names their test.

The harness RECORD deny (9735e7aaa98b–0986d82a856c) is a family of `data/<store>` rules that
protect the harness's own record from a tool-driven write. Every one of them has
a dedicated acceptance test that drives the real door (`REG.classify("fs.write"/
"fs.edit", …)` and `shell.exec`) and asserts the deny — yet the CONFIG rules were
never annotated with `proof:`, so `registry.policy_report()` reported them as
`never_fired_unproven` (the residue the operator must audit) in a build with no
matching traffic, and the Permissions page showed `◌!` instead of `◌`. 4016c2efc9f8 set
the precedent for the env/control-API rules; this is the same completion for the
store family.

Contract:
  A  every store rule (fs.write AND fs.edit) is in `never_fired_proof`, mapped to
     the test that exercises it;
  B  the three shared shell spellings (redirect / rm-mv / interpreter) are too;
  C  none of them is in `never_fired_unproven` (the residue);
  D  no shipped `proof:` is dangling (`a8bf7670167c` still holds).

Deterministic: temp data dir, no shell executed, no model, no server.
Run: python3 tests/acceptance/7af14fe34f48_store_deny_proofs.py
"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="sf-v1423-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "data", "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "data", "events.db")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                 # noqa: E402,F401 — breaks the import cycle
from longrun.tools import registry              # noqa: E402

registry._external_tools = lambda: {}           # never start an MCP client in a test

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:200]) if detail else ""))


rep = registry.policy_report()
proofs = rep.get("never_fired_proof") or {}
unproven = rep.get("never_fired_unproven") or []

# (pattern fragment, proving test) — the store-deny family, fs.write + fs.edit.
STORE = [
    (r"(^|/)data/goals(/|$)", "1f3a52f3bdcb_goal_store_write_guard"),
    (r"(^|/)data/(agents|teams|jobs|approvals(-v02)?)\.json$",
     "1a639b83fc13_harness_state_write_guard"),
    (r"(^|/)data/(job_costs\.jsonl|job_feedback\.jsonl)$", "9735e7aaa98b_ledger_write_guard"),
    (r"(^|/)data/(memory_attribution\.json|optimizer_runs\.jsonl)$",
     "b1cefb7c5e72_selfimprove_ledger_guard"),
    (r"(^|/)data/(skills\.digests\.json|policy_hits\.json)$", "645c211d6e86_data_home_record_guard"),
    (r"(^|/)data/webhooks\.json$", "da23eb215139_webhook_store_guard"),
    (r"(^|/)data/telegram\.json$", "e1c78bf10f5e_telegram_binding_guard"),
    (r"(^|/)data/(routines\.json|prices\.json)$", "786b63595551_routine_and_price_guard"),
    (r"(^|/)data/sequences\.json$", "0986d82a856c_sequence_history_guard"),
    (r"(^|/)data/events\.db(-(wal|shm|journal))?$", "7a57f3e4b097_eventsdb_sidecar_guard"),
]
# (pattern fragment, proving test) — the shared shell spellings.
SHELL = [
    (r"|\btee\b(?:[^\n;|&]*?|\s+(?:\$\([^)]*?|`[^`]*?)))data/(runs|sessions", "1a639b83fc13_harness_state_write_guard"),
    (r"deny:\b(?:rm|mv|truncate|shred|dd|cp|install)\b(?:[^\n;|&]*?", "1a639b83fc13_harness_state_write_guard"),
    (r"(?:python[0-9.]*|node|perl|ruby)", "1a639b83fc13_harness_state_write_guard"),
]

bad = []
for frag, test in STORE:
    for prefix in ("fs.write:deny:", "fs.edit:deny:"):
        keys = [k for k in proofs if k.startswith(prefix) and frag in k]
        if len(keys) != 1 or proofs[keys[0]] != test:
            bad.append("%s*%s -> want %s, got %s" % (prefix, frag, test, [proofs.get(k) for k in keys]))
check("A every store rule (fs.write + fs.edit) is proven by its test", not bad, "; ".join(bad))

bad = []
for frag, test in SHELL:
    keys = [k for k in proofs if k.startswith("shell.exec:deny:") and frag in k]
    if len(keys) != 1 or proofs[keys[0]] != test:
        bad.append("shell.exec:deny:*%s -> want %s, got %s" % (frag, test, [proofs.get(k) for k in keys]))
check("B every shared shell spelling is proven by its test", not bad, "; ".join(bad))

# C — none of the family is in the unproven residue.
fam = []
for frag, _ in STORE:
    for prefix in ("fs.write:deny:", "fs.edit:deny:"):
        fam += [k for k in unproven if k.startswith(prefix) and frag in k]
fam += [k for k in unproven if k.startswith("shell.exec:deny:")
        and any(f in k for f, _ in SHELL)]
check("C no store/shell rule is left in never_fired_unproven", not fam, "; ".join(fam))

# D — no dangling proof (a8bf7670167c unregressed).
check("D every shipped proof resolves", rep.get("proof_unresolved") == [],
      rep.get("proof_unresolved"))

print("\n---\nv1423: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
