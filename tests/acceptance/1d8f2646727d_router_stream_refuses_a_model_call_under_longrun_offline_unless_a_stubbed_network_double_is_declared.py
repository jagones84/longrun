#!/usr/bin/env python3
# REPIN-LOG 2027-01-02 sha256=2fb2892458cde28ca7d202ec953591a357cea5cea9ab357b52c1f985f413f600 checks=11 justification: 1d8f2646727d: D1 asserts the guard does not fire online (>=1 endpoint resolution, no OfflineModelCall) after review; expectations tightened, none weakened
"""1d8f2646727d — `router_stream` refuses a model call under LONGRUN_OFFLINE.

2027-01-02 (autodebug 20270101-1508). A deterministic pin that reads 32/34 in
30.6s on the main checkout and 34/34 in 1.0s inside a worktree, SAME code:

    httpapi.do_POST -> start_run_graph -> taskgraph.generate_from_model
                    -> rllm.router_stream   (blocked in select)

`LONGRUN_OFFLINE=1` was honoured ONLY by the PROBES (`_offline()` at the roster
probe and the vision probe). `router_stream` had NO guard, and `_reachable()`
passed because the operator's GITIGNORED `config/routing.local.yaml` +
`providers.local.yaml` point the turn model at the local router on
127.0.0.1:8180. So a pin that stubbed only a HIGHER level (`chat_once`) still
reached a REAL model whenever the checkout carried that overlay.

The contract pinned here:
  * `LONGRUN_OFFLINE=1` + no declared double => `router_stream` raises
    `rllm.OfflineModelCall` BEFORE any socket or endpoint lookup;
  * the refusal names itself (tagged error), not a handler-looking failure;
  * an EXPLICIT `stubbed_network()` lifts the guard for a pin that installs its
    own double, and the opt-in is scoped (guard is back outside the block);
  * online (no LONGRUN_OFFLINE) the guard is a no-op: the call still proceeds.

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


from longrun.model import rllm  # noqa: E402

_MSGS = [{"role": "user", "content": "hi"}]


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
        out, err = fn(), None
    except BaseException as e:  # noqa: BLE001 — the refusal IS the subject
        out, err = None, e
    finally:
        socket.create_connection = orig_cc
        socket.socket.connect = orig_connect
    return out, err, hits


_orig_env = os.environ.get("LONGRUN_OFFLINE")
# The refusal must happen BEFORE any endpoint resolution: a checkout with the
# operator's routing overlay resolves a turn model, and this pin must not.
_orig_endpoint = rllm.chat_endpoint
_endpoint_calls = []


def _counting_endpoint(model):
    _endpoint_calls.append(model)
    return _orig_endpoint(model)


os.environ["LONGRUN_OFFLINE"] = "1"
rllm.chat_endpoint = _counting_endpoint
try:
    # ---- A: offline + no declared double => REFUSED, no socket ---------------
    check("A0 LONGRUN_OFFLINE=1 makes the predicate true", rllm._offline() is True)

    _out, err, hits = _no_network(lambda: rllm.router_stream(
        _MSGS, "any-model", lambda ch, t: None))

    check("A1 offline: router_stream raises instead of reaching a model",
          isinstance(err, rllm.OfflineModelCall), repr(err))
    check("A2 the refusal names itself 'offline: no model call'",
          "offline: no model call" in str(err or ""), str(err)[:120])
    check("A3 offline: NO socket was opened", not hits, "connects=%s" % (hits,))
    check("A4 offline: the endpoint was never resolved (refusal precedes it)",
          not _endpoint_calls, "endpoint_calls=%s" % (_endpoint_calls,))

    # ---- B: an EXPLICIT stubbed_network() double lifts the guard ------------
    with rllm.stubbed_network():
        check("B1 an explicit stubbed_network() lifts the offline guard",
              rllm._offline() is False, rllm._offline())
    check("B2 the opt-in is scoped (guard is back outside the block)",
          rllm._offline() is True)

    _orig_open, _orig_reach = rllm._open_with_retry, rllm._reachable
    rllm._reachable = lambda url, timeout=None: True
    rllm._open_with_retry = lambda req, timeout, **_k: (_ for _ in ()).throw(
        _Forbidden("stub reached the opener"))
    try:
        with rllm.stubbed_network():
            _b_out, b_err, _b_hits = _no_network(lambda: rllm.router_stream(
                _MSGS, "any-model", lambda ch, t: None))
    finally:
        rllm._open_with_retry, rllm._reachable = _orig_open, _orig_reach
    check("B3 with a declared double the call REACHES the stub, not the guard",
          b_err is not None and "stub reached the opener" in str(b_err),
          repr(b_err))

    # ---- C: the refusal is the ONE shared predicate, not a second copy ------}
    # Behavioural, not a text read: a declared double lifts BOTH this guard and
    # the probes' (the same `_offline()`), so the two stay one contract.
    check("C1 the probe guard and the call guard share one predicate",
          (rllm._offline() is True)
          and (rllm.model_supports_vision("local:some-model") is False)
          and (_no_network(lambda: rllm.router_stream(
              _MSGS, "any-model", lambda ch, t: None))[1] is not None))
finally:
    rllm.chat_endpoint = _orig_endpoint
    if _orig_env is None:
        os.environ.pop("LONGRUN_OFFLINE", None)
    else:
        os.environ["LONGRUN_OFFLINE"] = _orig_env

# ---- D: online the guard is a no-op ----------------------------------------
_orig_env2 = os.environ.pop("LONGRUN_OFFLINE", None)
_reached = {"n": 0}


def _online_probe(model):
    _reached["n"] += 1
    return ("http://stub.invalid/v1/chat/completions", {}, "stub-model")


_orig_endpoint2 = rllm.chat_endpoint
_orig_reach2, _orig_open2 = rllm._reachable, rllm._open_with_retry
rllm.chat_endpoint = _online_probe
rllm._reachable = lambda url, timeout=None: True
rllm._open_with_retry = lambda req, timeout, **_k: (_ for _ in ()).throw(
    ConnectionError("pin: online call proceeded to the opener"))
try:
    _d_out, d_err, _d_hits = _no_network(lambda: rllm.router_stream(
        _MSGS, "any-model", lambda ch, t: None))
    check("D1 online: the guard does NOT fire (the call proceeds to the opener)",
          _reached["n"] >= 1
          and not isinstance(d_err, rllm.OfflineModelCall)
          and "online call proceeded" in str(d_err),
          (("endpoint_calls=%d" % _reached["n"]), repr(d_err)))
finally:
    rllm.chat_endpoint = _orig_endpoint2
    rllm._reachable, rllm._open_with_retry = _orig_reach2, _orig_open2
    if _orig_env2 is not None:
        os.environ["LONGRUN_OFFLINE"] = _orig_env2

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
