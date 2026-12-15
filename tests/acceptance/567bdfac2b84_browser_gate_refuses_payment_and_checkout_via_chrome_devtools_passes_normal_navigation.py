#!/usr/bin/env python3
"""567bdfac2b84 — gap G3 (safe subset): the browser gate refuses payments.

Browser automation via the chrome-devtools MCP server is allowed for
reading and navigating; payment/checkout is refused BY DESIGN at the
mcp_client.call_tool choke point — longrun has no wallet and no payment
approval circuit, and the analysis says that stays out of scope.

  C1 a chrome-devtools navigation to a normal page passes the gate
  C2 a click/fill carrying a checkout URL is refused, reason names the rule
  C3 a fill carrying card details text is refused
  C4 a non-browser MCP tool with the word 'payment' in its args is NOT
     gated (the gate is scoped to browser-automation servers)
  C5 call_tool itself returns the refusal dict for a gated call without
     any server needing to be connected (refusal happens first)

Deterministic: pure function + one choke-point call, no browser, no network.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.interop import browser_gate, mcp_client  # noqa: E402

CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append(bool(ok))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


ok, _ = browser_gate.check("chrome-devtools__navigate_page",
                           {"url": "https://example.com/docs"})
check("C1", ok, "normal navigation passes")

ok, reason = browser_gate.check(
    "chrome-devtools__click",
    {"uid": "pay", "url": "https://shop.example/checkout/confirm"})
check("C2", not ok and "payment" in reason, reason)

ok, reason = browser_gate.check(
    "chrome-devtools__fill", {"uid": "cc", "value": "card_number 4242"})
check("C3", not ok, reason)

ok, _ = browser_gate.check("github__create_issue",
                           {"title": "payment docs", "body": "about billing"})
check("C4", ok, "non-browser tools are not gated")

res = mcp_client.call_tool(
    "chrome-devtools__navigate_page", {"url": "https://x.example/checkout"})
check("C5", res.get("ok") is False and res.get("refused_by") == "browser_gate",
      str(res.get("error"))[:80])

print("browser gate pin: %d/%d" % (sum(CHECKS), len(CHECKS)))
sys.exit(0 if all(CHECKS) else 1)
