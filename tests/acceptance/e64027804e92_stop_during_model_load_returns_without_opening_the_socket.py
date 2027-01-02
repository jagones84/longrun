#!/usr/bin/env python3
# REPIN-LOG 2027-01-02 sha256=13db458732a3cc79e6d7c7269121f4a591af7a37ceb1cfa722c9b2425c784b20 checks=4 justification: e64027804e92: stubs urlopen and calls router_stream, so the double is declared with stubbed_network() (entered and closed); expectations unchanged
"""e64027804e92 — Stop during model load must NOT open (or keep opening) the socket.

Operator (2026-12-15): pressing Stop while the model is LOADING does nothing —
the turn stays hostage until the provider answers or the full timeout elapses.
Measured in the code: `router_stream` checks `cancel` only inside the streaming
read loop and before the non-streaming fallback, NEVER before the first
blocking `urlopen` (rllm.py `_open_with_retry`), and `_open_with_retry` itself
has no cancel at all — so a Stop arriving during connect or during the retry
backoff is ignored and the socket work continues anyway.

Contract pinned here:
  A) `cancel` already true BEFORE the call -> `router_stream` returns ("", "")
     without a single `urlopen`;
  B) `cancel` fires during the retry backoff -> no further open attempts;
  C) `cancel` fires during the non-streaming fallback's retries -> no further
     open attempts (the fallback re-issues the WHOLE generation; it must be
     as stoppable as the stream).

Deterministic: urlopen is a recording spy, `_reachable`/`chat_endpoint`/
`completion_body` are stubbed, no network, no server, no model.
"""
import io
import os
import sys
import tempfile
import urllib.error

_tmp = tempfile.mkdtemp(prefix="sf-e6402-")
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

import urllib.request  # noqa: E402

from longrun.model import rllm  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# 2027-01-02 (autodebug 20270101-1508): the pin stubs the transport and calls the
# REAL `router_stream` (it must still refuse BEFORE any open when cancel is
# true), so it declares the double explicitly — LONGRUN_OFFLINE forbids a SOCKET,
# not a stub.
_stub_net = rllm.stubbed_network()
_stub_net.__enter__()

# ---- recording spy on urlopen ------------------------------------------------
OPENED = []


def _spy_open(req, *a, **k):
    OPENED.append(getattr(req, "full_url", str(req)))
    raise ConnectionError("pin: socket reached the wire")


urllib.request.urlopen = _spy_open

# stubs: skip the reachability probe and any config lookups
rllm._reachable = lambda url: True
rllm.chat_endpoint = lambda model: ("http://stub.invalid/v1/chat/completions",
                                    {}, "stub-model")
rllm.completion_body = lambda *a, **k: {"model": "stub-model", "messages": []}
rllm.ROUTER_BACKOFF = 0.05  # keep the retry waits tiny

_MSGS = [{"role": "user", "content": "hi"}]


# ---- A. cancel true BEFORE the call: zero opens ------------------------------
try:
    answer, think = rllm.router_stream(
        _MSGS, "stub", lambda ch, txt: None, timeout=5, cancel=lambda: True)
    _a_err = None
except Exception as e:  # noqa: BLE001
    answer, think, _a_err = None, None, e
check("A cancel=True before the call returns empty WITHOUT opening the socket",
      answer == "" and think == "" and not OPENED and _a_err is None,
      (answer, think, OPENED, _a_err))

# ---- B. cancel fires during the retry backoff: no further opens --------------
OPENED.clear()
_state = {"n": 0}


def _cancel_after_first():
    _state["n"] += 1
    return _state["n"] > 1


try:
    rllm.router_stream(_MSGS, "stub", lambda ch, txt: None, timeout=5,
                       cancel=_cancel_after_first)
except Exception:  # noqa: BLE001 — the last error may propagate; opens are the subject
    pass
check("B a transient failure with cancel firing during backoff stops retrying "
      "(exactly ONE open)", len(OPENED) == 1, OPENED)

# ---- C. cancel fires during the non-streaming fallback's retries -------------
# Open #1 (streaming) fails FATAL (403 -> no retry); the except path falls into
# the non-streaming fallback whose open #2 fails TRANSIENT; `cancel` is true
# from the 2nd open on — the fallback must not retry.
OPENED.clear()


def _fatal_then_transient(req, *a, **k):
    OPENED.append("open")
    if len(OPENED) == 1:
        # real urlopen RAISES HTTPError for a 4xx/5xx — a returned HTTPError is
        # treated as a successful response and the fallback path never runs.
        raise urllib.error.HTTPError(req.full_url, 403, "forbidden",
                                     {}, io.BytesIO(b""))
    raise ConnectionError("transient")


urllib.request.urlopen = _fatal_then_transient

try:
    rllm.router_stream(_MSGS, "stub", lambda ch, txt: None, timeout=5,
                       cancel=lambda: len(OPENED) >= 2)
except Exception:  # noqa: BLE001
    pass
check("C the non-streaming fallback honours cancel during its retries "
      "(exactly TWO opens)", len(OPENED) == 2, OPENED)

# e64027804e92 closes the declared double (A/B/C above ran inside it).
_stub_net.__exit__(None, None, None)
print("%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
