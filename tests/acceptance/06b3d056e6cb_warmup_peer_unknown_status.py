#!/usr/bin/env python3
"""06b3d056e6cb — ensure_model must not stall on routers that report no load state.

Live failure (2026-12-21): an Architect turn on dgx:basalt/glimmer-basalt
waited minutes and died on a service restart. Root cause chain:
  * llama-swap lists Basalt PEER models in /v1/models with status=null, so
    _parse_roster marks them status="unknown", loaded=False — always;
  * the WebUI warm-up (httpapi) calls ensure_model(), which POSTs
    /models/load (llama.cpp-router API; llama-swap answers 404) and then
    polls model_loaded() for MODEL_LOAD_TIMEOUT (900s) for a "loaded" flag
    that peer can never publish;
  * the turn therefore stalls before its first token.

Pins:
  A) a status="unknown" roster entry passes through FAST: no load call,
     no poll, action=state_unknown_passthrough;
  B) a router answering 404 on /models/load fails FAST with
     action=load_unsupported (no 900s poll);
  C) unchanged behaviour for a state-known cold model: load is called and
     the poll observes the flip to loaded.

Deterministic, no network: router_models/_router_load are stubbed.
Run: python3 tests/acceptance/06b3d056e6cb_warmup_peer_unknown_status.py
"""
import os
import sys
import tempfile
import time
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-warmup-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_ROUTING_LOCAL"] = os.path.join(TMP, "routing.local.yaml")
for d in ("cfg", "sessions"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import rllm  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


PEER = {"data": [{"id": "basalt/glimmer-basalt", "status": None}]}
KNOWN_COLD = {"data": [{"id": "local-model", "status": {"value": "unloaded"}}]}
KNOWN_LOADED = {"data": [{"id": "local-model", "status": {"value": "loaded"}}]}

# ---- A: state-unknown peer passes through fast, no load call ----------------
calls = {"load": 0}


def _load_spy(alias, timeout=None):
    calls["load"] += 1
    return {}


rllm.router_models_orig = rllm.router_models
rllm.router_models = lambda: rllm._parse_roster(PEER)  # noqa: E731
rllm._router_load = _load_spy
t0 = time.time()
out = rllm.ensure_model("basalt/glimmer-basalt", timeout=30)
dt = time.time() - t0
check("A1 unknown-status peer returns fast (<5s)", dt < 5, round(dt, 2))
check("A2 action is state_unknown_passthrough",
      out.get("action") == "state_unknown_passthrough", out)
check("A3 no /models/load call was made", calls["load"] == 0, calls)

# ---- B: 404 on /models/load fails fast --------------------------------------
def _load_404(alias, timeout=None):
    raise urllib.error.HTTPError("http://router/models/load", 404, "not found", None, None)


rllm.router_models = lambda: rllm._parse_roster(KNOWN_COLD)  # noqa: E731
rllm._router_load = _load_404
t0 = time.time()
out = rllm.ensure_model("local-model", timeout=30)
dt = time.time() - t0
check("B1 404 load endpoint returns fast (<5s)", dt < 5, round(dt, 2))
check("B2 action is load_unsupported", out.get("action") == "load_unsupported", out)

# ---- C: known cold model still loads and the poll sees the flip -------------
state = {"n": 0}


def _roster_flip():
    state["n"] += 1
    return rllm._parse_roster(KNOWN_LOADED if state["n"] > 2 else KNOWN_COLD)


rllm.router_models = _roster_flip
rllm._router_load = _load_spy
out = rllm.ensure_model("local-model", timeout=30)
check("C1 known cold model loads via the poll", out.get("action") == "loaded", out)

rllm.router_models = rllm.router_models_orig
print("RESULT", sum(results), "/", len(results))
sys.exit(0 if all(results) else 1)
