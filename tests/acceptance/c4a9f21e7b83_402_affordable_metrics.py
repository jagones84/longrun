#!/usr/bin/env python3
"""c4a9f21e7b83 — a 402 that names an affordable envelope is REFIT, not fatal.

MEASURED (operator, live 2026-12-12): every subagent turn died with
"The provider accepted the key but this key has no credit left". The operator said
"not true, i have credits on deepseek" — and the provider's OWN body proves it:

    This request requires more credits, or fewer max_tokens. You requested up to
    32768 tokens, but can only afford 26472.

So the account was fine and the ENVELOPE was too big. `classify_retry` already
extracted that number into `affordable_max_tokens`, but nothing consumed it: a
`budget` disposition raised immediately, so a request that fits by asking for
fewer tokens was never sent.

Contract pinned here:
  A `_refit_max_tokens` shrinks `max_tokens` to the affordable number and keeps
    url, method and headers;
  B it returns None (no refit) when the body has no max_tokens or already asks
    for <= affordable — the 402 must then propagate unchanged;
  C `_open_with_retry` on a 402-with-afford retries ONCE with the smaller
    envelope and returns the second response;
  D a SECOND 402 propagates (a real budget wall is not an infinite retry);
  E a 402 with NO affordable number still raises immediately (unchanged).

Offline and deterministic: urlopen is monkeypatched, no network, no model.
"""
import io
import json
import sys
import urllib.error
import urllib.request

import os
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.model import rllm

BODY = {"model": "deepseek-flash", "max_tokens": 32768, "stream": True,
        "messages": [{"role": "user", "content": "hi"}]}

def _req(body=None):
    return urllib.request.Request(
        "https://api.deepseek.com/v1/chat/completions",
        data=json.dumps(body if body is not None else BODY).encode(),
        headers={"Authorization": "Bearer K", "Content-Type": "application/json"},
        method="POST")


def _402(afford=26472):
    msg = ("HTTP Error 402: Payment Required: This request requires more credits, "
           "or fewer max_tokens. You requested up to 32768 tokens, but can only "
           "afford %d." % afford)
    return urllib.error.HTTPError("https://api.deepseek.com/v1/chat/completions",
                                  402, msg, {}, io.BytesIO(msg.encode()))


# ---- A. the refit itself ----------------------------------------------------
new = rllm._refit_max_tokens(_req(), 26472)
check("A1 a refit returns a NEW request", isinstance(new, urllib.request.Request))
b = json.loads(new.data.decode())
check("A2 it shrinks max_tokens to the affordable number", b.get("max_tokens") == 26472, b.get("max_tokens"))
check("A3 everything else is preserved (messages/model)",
      b.get("messages") == BODY["messages"] and b.get("model") == BODY["model"])
check("A4 the url, method and auth survive",
      new.full_url == _req().full_url and new.get_method() == "POST"
      and (new.headers.get("Authorization") or "").startswith("Bearer"))

# ---- B. when NO refit is possible ------------------------------------------
check("B1 no max_tokens in the body -> None",
      rllm._refit_max_tokens(_req({"model": "x"}), 100) is None)
check("B2 already <= affordable -> None (nothing to shrink)",
      rllm._refit_max_tokens(_req({"max_tokens": 100}), 26472) is None)
check("B3 a non-JSON body -> None, never a crash",
      rllm._refit_max_tokens(
          urllib.request.Request("https://x/", data=b"not json"), 100) is None)

# ---- C/D/E. the retry loop -------------------------------------------------
_real = rllm.urllib.request.urlopen
calls = []

def fake_urlopen(req, timeout=None):
    calls.append(json.loads(req.data.decode()).get("max_tokens"))
    if len(calls) == 1:
        raise _402()
    return "OK-RESPONSE"

rllm.urllib.request.urlopen = fake_urlopen
try:
    out = rllm._open_with_retry(_req(), 10, model="deepseek:deepseek-flash")
    check("C1 a 402-with-afford returns the response of the SMALLER request",
          out == "OK-RESPONSE", out)
    check("C2 it sent exactly TWO requests, the second shrunk",
          calls == [32768, 26472], calls)
finally:
    rllm.urllib.request.urlopen = _real

calls.clear()
def always402(req, timeout=None):
    calls.append(json.loads(req.data.decode()).get("max_tokens"))
    raise _402()

rllm.urllib.request.urlopen = always402
try:
    rllm._open_with_retry(_req(), 10, model="deepseek:deepseek-flash")
    check("D1 a second 402 propagates", False, "no exception")
except urllib.error.HTTPError as e:
    check("D1 a second 402 propagates (a real budget wall is final)", e.code == 402)
    check("D2 it did NOT loop (exactly two attempts)", len(calls) == 2, calls)
finally:
    rllm.urllib.request.urlopen = _real

calls.clear()
def no_afford(req, timeout=None):
    calls.append(1)
    raise _402(afford=0)

rllm.urllib.request.urlopen = no_afford
try:
    # afford=0 makes the message name 0 tokens: _refit returns None (cur > 0 but
    # the afford parse yields 0 -> shrink to 0 is nonsense and the body check
    # fails), so the ORIGINAL 402 must propagate with a single attempt.
    rllm._open_with_retry(_req(), 10, model="m")
    check("E1 a 402 with no usable afford raises", False, "no exception")
except urllib.error.HTTPError as e:
    check("E1 a 402 with no usable afford still raises (unchanged path)", e.code == 402)
    check("E2 and it tried only once", len(calls) == 1, calls)
finally:
    rllm.urllib.request.urlopen = _real

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
