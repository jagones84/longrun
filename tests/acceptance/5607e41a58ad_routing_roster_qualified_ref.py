#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (routing roster qualified ref) — pins wording/structure/call-shape in model; drift reddens it with the behaviour intact
"""5607e41a58ad — routing roster qualified ref

WHY: two CONFIRMED routing defects (integrator-reproduced 2026-12-14).
C-001: providers.resolve('dgx:strata-qwen4-35b-a3b') succeeds but
  rllm.ensure_model answers unknown_model, because model_loaded compares the
  FULL provider-qualified ref against bare roster aliases.
C-002: the code default ROUTER_BASE is http://127.0.0.1:8080 (connection
  refused; the live llama-swap router is on :8180) and _parse_roster only
  reads the old status.value/args/meta.n_ctx shape, while the live
  /v1/models serves id/name/object/owned_by (+meta.llamaswap, optional
  status.value) — so router_models()==[] and pick()==None forever.

Deterministic: fixture rosters + a stubbed providers catalogue, no model,
no network, no server. The live-schema sample below is the RECORDED
:8180 /v1/models shape (curl 2026-12-14), trimmed to two entries.

Run: python3 tests/acceptance/5607e41a58ad_routing_roster_qualified_ref.py
"""
import os
import sys

# The env override must win over the code default: set BEFORE any import.
os.environ["LONGRUN_ROUTER"] = "http://127.0.0.1:9"

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import providers  # noqa: E402
from longrun.model import rllm  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# A fixture catalogue: `dgx` is a LOCAL provider serving the roster alias,
# the same shape the integrator reproduced against.
_ORIG_LOAD = providers.load
providers.load = lambda reload=False: {
    "default": "dgx:strata-qwen4-35b-a3b",
    "providers": [
        {"id": "dgx", "local": True, "base_url": "http://127.0.0.1:8180/v1",
         "models": [{"id": "strata-qwen4-35b-a3b"},
                    {"id": "qwen27b-swift-unc"}]},
    ],
}

# A fixture roster in the NORMALISED shape router_models() returns.
_FIXTURE = [
    {"alias": "strata-qwen4-35b-a3b", "status": "loaded", "loaded": True,
     "failed": False, "n_ctx": 131072, "mmproj": False},
    {"alias": "qwen27b-swift-unc", "status": "unloaded", "loaded": False,
     "failed": False, "n_ctx": 32768, "mmproj": False},
]
_ORIG_ROSTER = rllm.router_models
rllm.router_models = lambda: [dict(m) for m in _FIXTURE]

try:
    # ---- C-001: a qualified ref resolves against the bare roster ------------
    check("A1 providers.resolve takes the qualified ref",
          providers.resolve("dgx:strata-qwen4-35b-a3b") is not None)
    _loaded, _m = rllm.model_loaded("dgx:strata-qwen4-35b-a3b")
    check("A2 model_loaded strips the provider prefix",
          _loaded is True and (_m or {}).get("alias") == "strata-qwen4-35b-a3b",
          "loaded=%r m=%r" % (_loaded, _m))
    _res = rllm.ensure_model("dgx:strata-qwen4-35b-a3b")
    check("A3 ensure_model on a qualified loaded ref is NOT unknown_model",
          _res.get("action") != "unknown_model" and _res.get("loaded") is True,
          _res)
    check("A4 model_context_window strips the provider prefix",
          rllm.model_context_window("dgx:qwen27b-swift-unc") == 32768,
          rllm.model_context_window("dgx:qwen27b-swift-unc"))
    check("A5 a bare alias still resolves exactly as before",
          rllm.model_loaded("strata-qwen4-35b-a3b")[0] is True
          and rllm.model_loaded("no-such-model") == (False, None))
finally:
    rllm.router_models = _ORIG_ROSTER

# ---- C-002a: the parser reads the LIVE llama-swap schema --------------------
_LIVE = {"object": "list", "data": [
    {"id": "strata-qwen4-35b-a3b", "object": "model", "created": 1797189465,
     "owned_by": "llama-swap", "name": "strata: qwen4-35b",
     "meta": {"llamaswap": {"aliases": ["qwen4"], "type": "model"}},
     "status": {"value": "unloaded"}},
    {"id": "basalt/inkling-basalt", "object": "model", "created": 1797189465,
     "owned_by": "llama-swap", "name": "basalt: inkling-basalt",
     "meta": {"llamaswap": {"peerID": "basalt", "type": "peer"}}},
]}
_live = rllm._parse_roster(_LIVE)
check("B1 the live schema parses to one entry per model",
      [m["alias"] for m in _live]
      == ["strata-qwen4-35b-a3b", "basalt/inkling-basalt"], _live)
check("B2 live status.value maps to loaded/failed honestly",
      _live[0]["loaded"] is False and _live[0]["failed"] is False
      and _live[1]["loaded"] is False and _live[1]["failed"] is False, _live)

_OLD = {"data": [
    {"id": "qwen27b", "status": {"value": "loaded", "args": ["--ctx-size", "32768"]},
     "meta": {"n_ctx": 0}},
    {"id": "broken", "status": {"value": "error", "failed": True},
     "meta": {"n_ctx": 4096}},
]}
_old = rllm._parse_roster(_OLD)
check("B3 the old schema still parses (loaded + ctx-size + failed)",
      _old[0]["loaded"] is True and _old[0]["n_ctx"] == 32768
      and _old[1]["failed"] is True and _old[1]["loaded"] is False, _old)

# ---- C-002b: the default base is live and overridable -----------------------
_SRC = open(os.path.join(REPO, "src", "longrun", "model", "rllm.py"),
            encoding="utf-8").read()
check("C1 the code default is the live router (:8180), not the dead :8080",
      'os.environ.get(ROUTER_ENV, "http://127.0.0.1:8180")' in _SRC, "see rllm.py")
check("C2 no stale :8080 default literal remains in backend source",
      '"http://127.0.0.1:8080"' not in _SRC, "stale default present")
check("C3 LONGRUN_ROUTER stays the ONE env override, read in ONE module",
      rllm.ROUTER_ENV == "LONGRUN_ROUTER"
      and rllm.ROUTER_BASE == "http://127.0.0.1:9", rllm.ROUTER_BASE)
_ENV_TMPL = open(os.path.join(REPO, ".env.template"), encoding="utf-8").read()
check("C4 .env.template documents LONGRUN_ROUTER + the live default",
      "LONGRUN_ROUTER" in _ENV_TMPL and "8180" in _ENV_TMPL, ".env.template")

providers.load = _ORIG_LOAD

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
