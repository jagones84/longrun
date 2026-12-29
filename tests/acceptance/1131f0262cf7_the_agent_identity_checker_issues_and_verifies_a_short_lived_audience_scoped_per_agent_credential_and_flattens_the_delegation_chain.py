#!/usr/bin/env python3
"""1131f0262cf7 — the agent identity checker issues and verifies a short lived audience scoped per agent credential and flattens the delegation chain

Source: AWS IAM agent & workload identity (preview, 2026-12) — each agent gets
its OWN identity, SPIFFE-compliant, short-lived and STS-issued — plus the IETF
AIMS draft and OpenID "Identity Management for Agentic AI" (the Workload
Authorization Grant, 2026-12), where an agent exchanges its platform credential
for a target-scoped one and a static API key is named an antipattern. Searched
for the 2026-12-29 auto-scheduled harness update. Longrun signs a peer Agent Card
(`interop/acp.py`) and binds a subagent's authority down a delegation chain, but
nothing mints or verifies a per-agent CREDENTIAL; `interop/agent_identity.py` is
that pure, fail-closed half, reached through
`python3 forge.py agent-identity <action> FILE.json`.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `issue` refuses (fail-closed) a non-SPIFFE subject, an empty audience, a
     missing key and a TTL past the ceiling; a valid mint carries a token,
     claims and an `exp` exactly `iat + ttl`;
  3. `verify` is `valid=True` only on a matching signature, an unexpired window
     and the right audience; a tampered token, a wrong audience and an `alg=none`
     downgrade are all rejected;
  4. `delegation` flattens the RFC 8693 `act` chain and counts its depth;
  5. `advise` maps a deployment profile onto the identity hygiene it lacks;
  6. the CLI group exists and reaches issue/verify/delegation/advise.

Anti-vacuity: a missing key and an empty audience are both exercised.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/1131f0262cf7_the_agent_identity_checker_issues_and_verifies_a_short_lived_audience_scoped_per_agent_credential_and_flattens_the_delegation_chain.py
"""
import base64
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-194-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import agent_identity as AI  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


KEY = "s3cr3t-signing-key"
SUBJ = "spiffe://longrun/agent/A1"
AUD = "api://toolhost"
T0 = 1_000_000


def _b64(obj):
    return base64.urlsafe_b64encode(
        json.dumps(obj).encode("utf-8")).rstrip(b"=").decode("ascii")


# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: issue without a key is refused (fail-closed)",
      AI.issue(SUBJ, AUD, None, now=T0).get("error") == "no-key")
check("self-test: issue without an audience is refused",
      AI.issue(SUBJ, "", KEY, now=T0).get("error") == "no-audience")

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(AI.FORMAT, str) and AI.FORMAT.strip() != "")

# ---- 2. issue ---------------------------------------------------------------
check("a non-SPIFFE subject is refused",
      AI.issue("agent-1", AUD, KEY, now=T0).get("error") == "bad-subject")
check("a TTL past the ceiling is refused",
      AI.issue(SUBJ, AUD, KEY, ttl_seconds=AI.MAX_TTL + 1, now=T0).get("error") == "ttl-too-long")
issued = AI.issue(SUBJ, AUD, KEY, ttl_seconds=300, now=T0)
check("a valid mint carries a token, its claims and exp = iat + ttl",
      issued["format"] == AI.FORMAT and issued["token"].count(".") == 2
      and issued["claims"]["sub"] == SUBJ and issued["claims"]["aud"] == AUD
      and issued["exp"] == T0 + 300, issued.get("claims"))
check("the credential is short-lived and audience-scoped by construction",
      issued["claims"]["exp"] - issued["claims"]["iat"] == 300
      and issued["claims"]["aud"] == AUD)

# ---- 3. verify --------------------------------------------------------------
tok = issued["token"]
good = AI.verify(tok, KEY, audience=AUD, now=T0 + 10)
check("a fresh token verifies valid with the right audience",
      good["valid"] is True and good["subject"] == SUBJ and good["format"] == AI.FORMAT, good)
check("a wrong audience is refused",
      AI.verify(tok, KEY, audience="api://other", now=T0 + 10)["reason"] == "audience-mismatch")
check("an expired token is refused",
      AI.verify(tok, KEY, audience=AUD, now=T0 + 3600)["reason"] == "expired")
check("a wrong key is refused (bad signature)",
      AI.verify(tok, "another-key", audience=AUD, now=T0 + 10)["reason"] == "bad-signature")
tampered = tok[:-2] + ("AA" if tok[-2:] != "AA" else "BB")
check("a tampered token is refused",
      AI.verify(tampered, KEY, audience=AUD, now=T0 + 10)["valid"] is False)
none_tok = _b64({"alg": "none", "typ": "JWT"}) + "." + \
    _b64({"sub": SUBJ, "aud": AUD, "iat": T0, "exp": T0 + 9999}) + "."
check("an alg=none downgrade is refused (bad-alg)",
      AI.verify(none_tok, KEY, audience=AUD, now=T0 + 10)["reason"] == "bad-alg")
check("a malformed token is refused, never raised",
      AI.verify("not-a-token", KEY)["valid"] is False)

# ---- 4. delegation ----------------------------------------------------------
direct = AI.delegation({"sub": SUBJ})
check("a token with no act chain is direct",
      direct["verdict"] == "direct" and direct["depth"] == 0, direct)
chain = AI.delegation({"sub": "spiffe://caller",
                       "act": {"sub": "spiffe://agent/A1",
                               "act": {"sub": "spiffe://agent/A2"}}})
check("the act chain flattens with depth and actors in order",
      chain["verdict"] == "delegated" and chain["depth"] == 2
      and chain["actors"] == ["spiffe://agent/A1", "spiffe://agent/A2"], chain)

# ---- 5. advise --------------------------------------------------------------
gaps = AI.advise({})
check("an unhardened deployment is told what it lacks",
      any(f["kind"] == "shared-credential" for f in gaps["findings"])
      and any(f["kind"] == "unbounded-delegation" for f in gaps["findings"]), gaps)
ready = AI.advise({"platform_issued": True, "per_agent_unique": True,
                   "short_lived": True, "audience_scoped": True,
                   "verifiable": True, "delegation_bounded": True})
check("a hardened deployment has no gaps",
      ready["findings"] == [] and ready["format"] == AI.FORMAT, ready)

# ---- 6. the CLI route exists and is a round group ---------------------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes an agent-identity group", "agent-identity" in sub.choices)
ai_cmd = (sub.choices["agent-identity"].get_default("fn")
          if "agent-identity" in sub.choices else None)
check("the agent-identity handler is a round group `harness` will list",
      ai_cmd is not None
      and (getattr(ai_cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["agent-identity"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches issue/verify/delegation/advise",
      {"issue", "verify", "delegation", "advise"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
