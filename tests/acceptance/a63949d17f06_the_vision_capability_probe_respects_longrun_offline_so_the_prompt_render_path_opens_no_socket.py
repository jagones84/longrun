#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the vision capability probe respects LONGRUN_OFFLINE.) — pins wording/structure/call-shape in model; drift reddens it with the behaviour intact
"""a63949d17f06 — the vision capability probe respects LONGRUN_OFFLINE.

2027-01-01. `b935d6ac529a` (a deterministic chat pin: "no live model, network,
or server", it exports `LONGRUN_OFFLINE=1` itself) failed on FIVE subtests with
`socket.connect(('127.0.0.1', 8180))` — the machine's REAL local router.

The stack named the seam: `chat_once -> system_fingerprint -> render_sections ->
runtext_model_text -> _vision_capability -> rllm.model_supports_vision` — the
PROMPT RENDER path probes the live roster with no offline guard. `roster()` in
the same module already had that guard (Round 90, added after THIS SAME PIN
caught it once); the newer vision probe did not, so the class came back.

The contract pinned here:
  * `LONGRUN_OFFLINE=1` => `model_supports_vision` opens NO socket, for a local
    provider and for the bare router base alike;
  * a catalogue `vision: true` is the USER's declaration and is still honoured
    offline (no probe is needed to believe it);
  * the guard is ONE predicate (`rllm._offline`) shared with `router_models`.

Deterministic: no server, no model, no network (connect is a hard spy).
"""
import os
import socket
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.model import providers, rllm  # noqa: E402


class _Forbidden(Exception):
    pass


def _no_network(fn):
    """Run `fn` with every socket connect turned into a recorded refusal."""
    orig_cc = socket.create_connection
    orig_connect = socket.socket.connect
    hits = []

    def cc(*a, **k):
        hits.append(a)
        raise _Forbidden("network forbidden")

    def connect(self, addr, *a, **k):
        hits.append(addr)
        raise _Forbidden("network forbidden")

    socket.create_connection = cc
    socket.socket.connect = connect
    try:
        out = fn()
    finally:
        socket.create_connection = orig_cc
        socket.socket.connect = orig_connect
    return out, hits


_orig_env = os.environ.get("LONGRUN_OFFLINE")
_orig_resolve = providers.resolve


class _LocalProvider(dict):
    pass


# A LOCAL provider with a base_url: the shape that reaches the router roster.
_LOCAL = _LocalProvider({"id": "local", "local": True,
                         "base_url": "http://127.0.0.1:8180/v1",
                         "models": [{"id": "some-local-model"}]})

os.environ["LONGRUN_OFFLINE"] = "1"
providers.resolve = lambda alias: (_LOCAL, "some-local-model")
try:
    # ---- A: offline opens no socket -------------------------------------------
    check("A0 the offline predicate reads LONGRUN_OFFLINE", rllm._offline() is True)
    # A0a (2027-01-01 regression): LONGRUN_OFFLINE forbids a SOCKET, not a TEST
    # DOUBLE. A pin that stubs `urllib.request.urlopen` to answer with a roster
    # payload (d5a89d5d80d2, 6280a54b4d02) must still reach the probe: the first
    # cut of this guard returned False before the stub and turned both of them red
    # under the battery's LONGRUN_OFFLINE=1.
    _real = rllm.urllib.request.urlopen
    try:
        rllm.urllib.request.urlopen = lambda *a, **k: None
        # NOT opted in: swapping the opener is NOT enough to lift the guard —
        # inferring it from the installed object would let a wrapper open a
        # real socket under LONGRUN_OFFLINE=1 (review finding).
        check("A0a offline: a bare opener swap does NOT lift the guard",
              rllm._offline() is True, rllm._offline())
        with rllm.stubbed_network():
            check("A0b offline: an EXPLICIT stubbed_network() lifts it",
                  rllm._offline() is False, rllm._offline())
        check("A0c the opt-in is scoped (guard is back outside the block)",
              rllm._offline() is True)
    finally:
        rllm.urllib.request.urlopen = _real

    out, hits = _no_network(lambda: rllm.model_supports_vision("local:some-local-model"))
    check("A1 offline: a local model's vision probe opens NO socket",
          not hits, "connect attempts=%s" % (hits,))
    check("A2 offline: an unprobed model is text-only (conservative)",
          out is False, out)

    out2, hits2 = _no_network(lambda: rllm.router_models())
    check("A3 offline: router_models still opens no socket (Round 90 guard intact)",
          not hits2 and out2 == [], (hits2, out2))

    # ---- B: a user's declaration is still honoured ----------------------------
    _VIS = _LocalProvider({"id": "local", "local": True,
                           "base_url": "http://127.0.0.1:8180/v1",
                           "models": [{"id": "sorry", "vision": True}]})
    providers.resolve = lambda alias: (_VIS, "sorry")
    out3, hits3 = _no_network(lambda: rllm.model_supports_vision("local:sorry"))
    check("B1 a catalogue `vision: true` is honoured OFFLINE (no probe needed)",
          out3 is True, out3)
    check("B2 that answer also opened no socket", not hits3, hits3)

    # ---- C: the guard is ONE predicate, not a second copy --------------------
    src = open(os.path.join(REPO, "src", "longrun", "model", "rllm.py"),
               encoding="utf-8").read()
    check("C1 the module defines ONE offline predicate",
          src.count("def _offline(") == 1, src.count("def _offline("))
    check("C2 model_supports_vision consults it",
          "if _offline():" in src.split("def model_supports_vision")[1].split("\ndef ")[0])
finally:
    providers.resolve = _orig_resolve
    if _orig_env is None:
        os.environ.pop("LONGRUN_OFFLINE", None)
    else:
        os.environ["LONGRUN_OFFLINE"] = _orig_env

# ---- D: the live path still probes when NOT offline ---------------------------
_orig_env2 = os.environ.pop("LONGRUN_OFFLINE", None)
providers.resolve = lambda alias: (_LOCAL, "some-local-model")
try:
    with_net, hits4 = _no_network(lambda: rllm.model_supports_vision("local:some-local-model"))
    check("D1 online: the probe is attempted (no blanket skip)", bool(hits4), hits4)
    check("D2 online: an unreachable router still answers text-only",
          with_net is False, with_net)
finally:
    providers.resolve = _orig_resolve
    if _orig_env2 is not None:
        os.environ["LONGRUN_OFFLINE"] = _orig_env2

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
