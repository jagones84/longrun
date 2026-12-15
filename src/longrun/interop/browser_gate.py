"""Browser-automation safety gate (gap G3, safe subset).

Browser automation exists in the harness through the chrome-devtools MCP
server. The gap analysis closed G3 only in its safe subset, by design:

  * credentials for browser work come from the vault/env BY NAME (the MCP
    config already references ${VAR}; this gate adds no new secret path);
  * PAYMENT and CHECKOUT actions are refused, always — there is no wallet,
    no approval circuit and no exception flag. A refusal here is the feature;
  * everything else (navigate, read, click, fill on non-payment surfaces)
    passes untouched.

The gate is a pure function over (tool name, args): it inspects the target
URL and any text being filled/clicked for payment intent, only for tools of
browser-automation servers (default: chrome-devtools). It is wired at the
one choke point every external MCP call crosses, `mcp_client.call_tool`.
"""
from __future__ import annotations

import re

BROWSER_SERVERS = ("chrome-devtools",)

_PAYMENT_PATTERNS = (
    r"checkout", r"payment", r"billing", r"pay[_-]?now", r"buy[_-]?now",
    r"place[_-]?order", r"card[_-]?(number|details)", r"cvv", r"cvc",
    r"/pay(/|$|\?)", r"stripe\.com", r"paypal\.com",
)
_PAYMENT_RE = re.compile("|".join(_PAYMENT_PATTERNS), re.IGNORECASE)


def is_browser_tool(full_name: str) -> bool:
    head = (full_name or "").split("__", 1)[0]
    return head in BROWSER_SERVERS


def _flatten(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_flatten(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_flatten(v) for v in value)
    return ""


def check(full_name: str, args: dict | None) -> tuple[bool, str]:
    """(allowed, reason). Refusals name the rule so the agent can adapt."""
    if not is_browser_tool(full_name):
        return True, ""
    text = _flatten(args or {})
    m = _PAYMENT_RE.search(text)
    if m:
        return False, ("browser gate: payment/checkout actions are refused "
                       "by design (matched '%s'); longrun has no wallet or "
                       "payment approval circuit" % m.group(0))
    return True, ""
