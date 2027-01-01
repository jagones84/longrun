#!/usr/bin/env python3
"""37c5bbff9120 — governed memory promotion gate: a self-corroborated proposal is refused, an authority class needs an authenticated principal, and a chat-scoped remark does not become a durable fact

WHY: Longrun keeps the storage side of memory (`origin`, `expires_ts`,
`superseded_by`) but no write-side gate: nothing in `src/longrun/` mentions
corroboration, so a remark the agent stated to itself in one chat could become a
durable profile fact. `harness/checks/memory_promotion.py` is that gate. This pin
locks its contract: a proposal corroborated only by its own session is refused; an
authority class (authorization/policy) from an unauthenticated proposer is refused,
and must NAME that authenticated principal; a chat-turn source with a global scope is
scope inflation; a durable class with no validity window is refused; an independent
witness admits the write, and a superseding write to a missing record is refused as
dangling. A witness reusing the proposer's own (shaped) principal never corroborates.

Run: python3 tests/acceptance/37c5bbff9120_governed_memory_promotion_gate_a_self_corroborated_proposal_is_refused_an_authority_class_needs_an_authenticated_principal_and_a_chat_scoped_remark_does_not_become_a_durable_fact.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []

from longrun.harness.checks import memory_promotion as mp  # noqa: E402


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


print("format", mp.FORMAT)
check("format is declared", mp.FORMAT == "longrun-memory-promotion/1", mp.FORMAT)

PROPOSER = {"principal": "agent:A", "authenticated": False}
props = lambda **kw: dict({
    "memory_class": "fact", "purpose": "remember the deploy day", "key": "deploy_day",
    "source_units": [{"kind": "turn", "session": "s-1"}],
    "originating_principal": PROPOSER, "corroboration": [],
    "scope": "project:longrun", "owner": "agent:A", "retraction": "agent:A",
    "expires": "2027-06-01"}, **kw)

# 1. self-corroboration: witnesses from the proposal's own session do not count.
v = mp.validate(props(), witnesses=[{"session": "s-1", "principal": "agent:A"}])
check("self-corroboration refused", v["admit"] is False and v["code"] == "self_corroboration", v)

# 2. an authority class cannot be written by an unauthenticated proposer.
v = mp.validate(props(memory_class="policy", key="p1", scope="org"))
check("untrusted authority refused", v["admit"] is False and v["code"] == "untrusted_authority", v)

# 3. the same class passes once the principal is authenticated.
v = mp.validate(props(memory_class="policy", key="p1", scope="org",
                      originating_principal={"principal": "operator", "authenticated": True}))
check("authenticated authority admitted", v["admit"] is True and v["code"] == "authority", v)

# 4. a chat-turn source with a global scope is scope inflation, not a durable fact.
v = mp.validate(props(key="k2", scope="global"), witnesses=[{"session": "s-2", "principal": "u"}])

check("scope inflation refused", v["admit"] is False and v["code"] == "scope_inflation", v)

# 5. a durable class with no validity window is refused.
v = mp.validate(props(key="k3", expires=""), witnesses=[{"session": "s-2", "principal": "u"}])
check("no validity window refused", v["admit"] is False and v["code"] == "no_validity_window", v)

# 6. an independent witness admits the write and reports the corroboration.
v = mp.validate(props(key="k4"), witnesses=[{"kind": "customer_confirmed", "session": "s-9", "principal": "operator"}])
check("independent witness admits", v["admit"] is True and v["code"] == "admit", v)
check("corroboration is independent", v.get("corroboration", {}).get("independent") is True, v)

# 7. an incomplete proposal names the omitted fields.
v = mp.validate({"memory_class": "fact"})
check("incomplete refused", v["admit"] is False and v["code"] == "incomplete", v)

# 8. promote: a supersede aimed at a missing record is dangling, not applied.
out = mp.promote(props(key="k5", supersedes="missing-id"), {"entries": []}, witnesses=[{"session": "s-9", "principal": "operator"}])
check("dangling supersedes refused", out["action"] == "refuse" and out["code"] == "dangling_supersedes", out)

# 9. promote: no existing record means insert; an identical key in scope means noop.
out = mp.promote(props(key="k6"), {"entries": []}, witnesses=[{"session": "s-9", "principal": "operator"}])
check("fresh write inserts", out["action"] == "insert", out)
out = mp.promote(props(key="k6"), {"entries": [{"id": "e1", "key": "k6", "scope": "project:longrun"}]},
                 witnesses=[{"session": "s-9", "principal": "operator"}])
check("duplicate key is a noop", out["action"] == "noop" and out["code"] == "already_held", out)

# 10. batch: the write policy is stated and the refused count is honest.
rep = mp.advise({"now": "2027-01-01", "witnesses": [{"session": "s-9", "principal": "operator"}],
                 "store": {"entries": []},
                 "proposals": [props(key="k7"), props(key="k8", memory_class="policy")]})
check("batch counts honestly", rep["proposals"] == 2 and rep["admitted"] == 1 and rep["refused"] == 1, rep)
check("write policy is stated", "corroboration" in rep["write_policy"], rep)

# 11. review-hardening: the same PRINCIPAL in another session is still self-corroboration.
v = mp.validate(props(key="k10"), witnesses=[{"session": "s-2", "principal": "agent:A"}])
check("same principal in another session is self-corroboration",
      v["admit"] is False and v["code"] == "self_corroboration", v)

# 12. an empty source_units names no evidence, so the write is refused.
v = mp.validate(props(key="k9", source_units=[]),
                witnesses=[{"session": "s-9", "principal": "operator"}])
check("no evidence refused", v["admit"] is False and v["code"] == "no_evidence", v)

# 13. scope is case-insensitive: 'Global' is still an inflated scope.
v = mp.validate(props(key="k11", scope="Global"),
                witnesses=[{"session": "s-9", "principal": "operator"}])
check("uppercase scope still inflates", v["admit"] is False and v["code"] == "scope_inflation", v)

# 14. a plain fact may not claim the right to authorize.
v = mp.validate(props(key="k12", may_authorize=["deploy"]),
                witnesses=[{"session": "s-9", "principal": "operator"}])
check("unearned authority refused", v["admit"] is False and v["code"] == "unearned_authority", v)

# 15. a supersede aimed at a matching id in ANOTHER scope is dangling; in-scope applies.
cross = mp.promote(props(key="k13", supersedes="e9"),
                   {"entries": [{"id": "e9", "key": "kx", "scope": "project:other"}]},
                   witnesses=[{"session": "s-9", "principal": "operator"}])
check("cross-scope supersede is dangling",
      cross["action"] == "refuse" and cross["code"] == "dangling_supersedes", cross)
same = mp.promote(props(key="k14", supersedes="e10"),
                  {"entries": [{"id": "e10", "key": "ky", "scope": "project:longrun"}]},
                  witnesses=[{"session": "s-9", "principal": "operator"}])
check("same-scope supersede applies", same["action"] == "supersede", same)

# 16. review-hardening: a witness whose SHAPED principal is the proposer's own is
#     still self-corroboration (the principal is resolved, not stringified).
v = mp.validate(props(key="k15"),
                witnesses=[{"session": "s-2",
                            "principal": {"principal": "agent:A", "authenticated": False}}])
check("shaped-principal witness is self-corroboration",
      v["admit"] is False and v["code"] == "self_corroboration", v)

# 17. an authority class must NAME the authenticated principal, not just flag auth.
v = mp.validate(props(memory_class="policy", key="p2", scope="org",
                      originating_principal={"authenticated": True}))
check("unnamed authority refused",
      v["admit"] is False and v["code"] == "unnamed_authority", v)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
