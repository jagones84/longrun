#!/usr/bin/env python3
"""f8c775e91f5c — the SHIPPED provider file names no machine but the user's.

Operator: *"questa è un app generica chiunque può clonare da git … gli endpoint
locali vanno messi nei config … rendila veramente di git productions"*. Measured
2026-12-06 on a fresh clone: `config/providers.yaml` shipped the AUTHOR's private
endpoints — a llama.cpp router on the tailnet (`http://100.76.251.9:8080/v1`) and
five personal model ids — plus a loopback DGX router and a vLLM box. Every one was
`local: true`, so the harness treated it as USABLE, and with no cloud key present
`default_ref()` fell through to a local model that does not exist on the cloner's
machine. 7007850817e8 D3 already forbids publishing `100.76.251.9` in the README; the same
endpoint was published in a config file.

The shipped file must carry ONLY generic, reachable-with-a-key cloud providers
(and embedding-only ones). Per-machine endpoints belong in the gitignored overlay
`config/providers.local.yaml` (Settings ▸ Models writes it; template ships in
`config/examples/`). This pin holds that line.

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/f8c775e91f5c_onboard_shipped_providers_generic.py
"""
import ipaddress
import os
import sys
import urllib.parse

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SHIPPED = read("config", "providers.yaml")
DOC = yaml.safe_load(SHIPPED)
PROVIDERS = DOC.get("providers") or []


def _host(url):
    try:
        return (urllib.parse.urlsplit(str(url)).hostname or "").lower()
    except ValueError:
        return ""


def _is_private_host(host):
    if not host or host in ("localhost",):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # a DNS name (api.openai.com …) is public by construction
    return (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved
            or ip in ipaddress.ip_network("100.64.0.0/10"))


# ---- A: no shipped provider is a MACHINE -------------------------------------
locals_shipped = [p.get("id") for p in PROVIDERS if p.get("local")]
check("A1 no SHIPPED provider is flagged `local`", not locals_shipped, locals_shipped)

# A2 checks the ADDRESS a shipped provider points at. A harness-kind provider
# (`claude-code`, `codex`) has NO base_url — it resolves a CLI on PATH — so it
# carries no address to judge and is not what this pin guards (2026-12-26 re-pin).
private_shipped = [(p.get("id"), p.get("base_url")) for p in PROVIDERS
                   if p.get("base_url") and _is_private_host(_host(p.get("base_url")))]
check("A2 no SHIPPED base_url is a loopback / private / tailnet address",
      not private_shipped, private_shipped)

check("A3 the author's tailnet address is gone from the shipped file",
      "100.76.251.9" not in SHIPPED and "127.0.0.1" not in SHIPPED)

# ---- B: the shipped set is the generic cloud catalogue -----------------------
_ids = {p.get("id") for p in PROVIDERS}
for want in ("openrouter", "deepseek", "openai", "anthropic", "google"):
    check("B1 the shipped file offers the cloud provider `%s`" % want, want in _ids)
check("B2 embedding-only providers stay declared (cohere/voyage/jina)",
      {"cohere", "voyage", "jina"} <= _ids)

# ---- C: the shipped default points at a SHIPPED provider ---------------------
_default = str(DOC.get("default") or "")
_dpid = _default.split(":", 1)[0] if ":" in _default else ""
check("C1 the shipped default names a provider that IS shipped",
      bool(_dpid) and _dpid in _ids, "default=%r pid=%r" % (_default, _dpid))

# ---- D: onboarding docs agree (the template example must not name a dead id) --
TPL = read("config", "examples", "providers.local.example.yaml")
check("D1 the overlay template no longer disables a provider that is not shipped",
      "id: win" not in TPL)

print("\n---")
ok = sum(RESULTS)
print("%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
