#!/usr/bin/env python3
"""Agent workload identity — a short-lived, verifiable credential per agent.

Sources: AWS IAM agent & workload identity (preview, 2026-12): each agent gets
its OWN identity, SPIFFE-compliant, short-lived and STS-issued, so a request
records exactly which agent made it; the IETF AIMS draft and OpenID "Identity
Management for Agentic AI" (the Workload Authorization Grant, 2026-12): an agent
exchanges its platform credential for a target-scoped one, and a static API key
is named an antipattern. Checked 2026-12-29.

Longrun signs a peer Agent Card (`interop/acp.py`) and binds a subagent's
authority down a delegation chain (`agent/subagent.py:bind_authority`), and
`harness/checks/principals.py` intersects the principals that influenced an
action. None of these mint or verify a per-agent CREDENTIAL: the verifiable
"which agent, on whose behalf" that a downstream service checks before it acts.
This module is that credential, in the shape the standards converged on: a
short-lived, audience-scoped, signed token with a SPIFFE subject and an optional
`act` (on-behalf-of) chain.

Pure and stdlib-only (`hmac`, `hashlib`, `base64`, `json`). No network. Fail
closed: any doubt verifies to `valid=False`, and `alg=none` is refused.

  * `issue(subject, audience, key, ttl_seconds, now, on_behalf_of)` — mint it.
  * `verify(token, key, audience, now)` — check it (signature, exp/nbf, aud/act).
  * `delegation(claims)` — the on-behalf-of chain, validated.
  * `advise(profile)` — map a profile onto the identity hygiene it lacks.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

FORMAT = "longrun-agent-identity/1"
ALG = "HS256"
SUBJECT_SCHEMES = ("spiffe",)
DEFAULT_TTL = 300
MAX_TTL = 3600
DEFAULT_SKEW = 30
_REQUIRED = ("sub", "aud", "iat", "exp")


def _b64e(raw):
    """base64url without padding — the JWT compact form."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=")


def _b64d(text):
    if not isinstance(text, str):
        return None
    pad = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(text + pad)
    except (ValueError, TypeError):
        return None


def _key_bytes(key):
    if key is None:
        return None
    if isinstance(key, bytes):
        return key or None
    text = str(key)
    return text.encode("utf-8") if text else None


def _sign(signing_input, key):
    return hmac.new(key, signing_input, hashlib.sha256).digest()


def _jti(subject, audience, iat, key):
    """A deterministic id for an issuance — unique per (subject, aud, iat, key)."""
    seed = "%s|%s|%s|%s" % (subject, audience, iat, hashlib.sha256(key).hexdigest()[:16])
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _scheme_ok(subject):
    return any(str(subject).startswith(s + "://") for s in SUBJECT_SCHEMES)


def issue(subject, audience, key, ttl_seconds=DEFAULT_TTL, now=None, on_behalf_of=None):
    """Mint a short-lived, audience-scoped agent credential. Never raises.

    Refuses (fail-closed) a non-SPIFFE subject, an empty audience, a non-positive
    TTL beyond `MAX_TTL`, or a missing key — a credential that cannot be scoped
    or verified is not issued.
    """
    kb = _key_bytes(key)
    if kb is None:
        return {"format": FORMAT, "error": "no-key", "why": "a credential must be signed"}
    if not _scheme_ok(subject):
        return {"format": FORMAT, "error": "bad-subject",
                "why": "subject must be a %s:// workload identity" % "/".join(SUBJECT_SCHEMES)}
    if not str(audience or "").strip():
        return {"format": FORMAT, "error": "no-audience",
                "why": "an unscoped agent credential is a shared secret in disguise"}
    try:
        ttl = int(ttl_seconds)
    except (TypeError, ValueError):
        ttl = DEFAULT_TTL
    if ttl <= 0:
        return {"format": FORMAT, "error": "bad-ttl", "why": "ttl must be positive"}
    if ttl > MAX_TTL:
        return {"format": FORMAT, "error": "ttl-too-long",
                "why": "a long-lived agent credential is the static-key antipattern"}
    try:
        iat = int(float(now))
    except (TypeError, ValueError):
        iat = 0
    claims = {"sub": str(subject), "aud": str(audience), "iat": iat,
              "nbf": iat, "exp": iat + ttl, "iss": "longrun",
              "jti": _jti(str(subject), str(audience), iat, kb)}
    if isinstance(on_behalf_of, dict) and str(on_behalf_of.get("sub") or "").strip():
        claims["act"] = on_behalf_of
    header = {"alg": ALG, "typ": "JWT"}
    seg = (_b64e(json.dumps(header, separators=(",", ":")).encode("utf-8")) + b"." +
           _b64e(json.dumps(claims, separators=(",", ":")).encode("utf-8")))
    token = (seg + b"." + _b64e(_sign(seg, kb))).decode("ascii")
    return {"format": FORMAT, "token": token, "claims": claims, "exp": claims["exp"]}


def verify(token, key, audience=None, now=None, max_skew=DEFAULT_SKEW):
    """Verify an agent credential. Never raises; anything doubtful is invalid.

    Checks the signature first (and refuses any `alg` but `HS256`, so a
    downgraded `alg=none` token cannot pass), then `exp`/`nbf` with a small skew,
    then the audience. `valid=True` only when every check holds.
    """
    def _no(reason, **extra):
        out = {"format": FORMAT, "valid": False, "reason": reason}
        out.update(extra)
        return out

    kb = _key_bytes(key)
    if kb is None:
        return _no("no-key")
    if not isinstance(token, str) or token.count(".") != 2:
        return _no("malformed")
    h_seg, p_seg, s_seg = token.split(".")
    raw_sig = _b64d(s_seg)
    if raw_sig is None:
        return _no("malformed")
    try:
        header = json.loads(_b64d(h_seg) or b"")
    except (ValueError, TypeError):
        return _no("malformed")
    if not isinstance(header, dict) or header.get("alg") != ALG:
        return _no("bad-alg", alg=(header or {}).get("alg") if isinstance(header, dict) else None)
    expected = _sign((h_seg + "." + p_seg).encode("ascii"), kb)
    if not hmac.compare_digest(expected, raw_sig):
        return _no("bad-signature")
    try:
        claims = json.loads(_b64d(p_seg) or b"")
    except (ValueError, TypeError):
        return _no("malformed")
    if not isinstance(claims, dict):
        return _no("malformed")
    for name in _REQUIRED:
        if claims.get(name) in (None, ""):
            return _no("missing-claim", claim=name)
    try:
        ts = float(now)
    except (TypeError, ValueError):
        ts = 0.0
    try:
        skew = abs(float(max_skew))
    except (TypeError, ValueError):
        skew = DEFAULT_SKEW
    try:
        exp = float(claims["exp"])
        nbf = float(claims.get("nbf", claims["iat"]))
        iat = float(claims["iat"])
    except (TypeError, ValueError):
        return _no("bad-time-claim")
    if ts > exp + skew:
        return _no("expired", exp=exp)
    if ts + skew < nbf:
        return _no("not-yet-valid", nbf=nbf)
    if ts + skew < iat:
        return _no("iat-future", iat=iat)
    if audience is not None:
        aud = claims.get("aud")
        allowed = aud if isinstance(aud, list) else [aud]
        if str(audience) not in [str(a) for a in allowed]:
            return _no("audience-mismatch", aud=aud, expected=str(audience))
    return {"format": FORMAT, "valid": True, "claims": claims,
            "subject": claims.get("sub"), "exp": exp}


def delegation(claims):
    """The on-behalf-of chain (RFC 8693 `act`), flattened and validated.

    `effective_subject` is the outermost `sub` (the original caller); `actors`
    are the nested `act.sub` values, innermost last. `depth` is the chain length,
    so a service can cap it: an unbounded chain is an unbounded delegation.
    """
    claims = claims if isinstance(claims, dict) else {}
    actors = []
    node = claims.get("act")
    for _ in range(64):
        if not isinstance(node, dict) or not str(node.get("sub") or "").strip():
            break
        actors.append(str(node["sub"]))
        node = node.get("act")
    return {"format": FORMAT, "subject": claims.get("sub"),
            "effective_subject": claims.get("sub"), "actors": actors,
            "depth": len(actors), "verdict": "delegated" if actors else "direct"}


def advise(profile):
    """Map a deployment profile onto the agent-identity hygiene it lacks."""
    have = {str(k) for k, v in (profile or {}).items() if v}
    checks = (
        ("platform_issued", "shared-credential",
         "the platform must issue the identity, not a hand-shared key"),
        ("per_agent_unique", "identity-reuse",
         "one identity per agent; a shared identity cannot attribute a request"),
        ("short_lived", "long-lived-secret",
         "issue with a short ttl and rotate; a long-lived key is the antipattern"),
        ("audience_scoped", "unscoped",
         "scope every credential to its audience, never a global one"),
        ("verifiable", "unverifiable",
         "a downstream must verify signature + exp + aud before it acts"),
        ("delegation_bounded", "unbounded-delegation",
         "cap the on-behalf-of chain depth"),
    )
    findings = [{"kind": kind, "why": why}
                for key, kind, why in checks if key not in have]
    return {"format": FORMAT, "findings": findings}
