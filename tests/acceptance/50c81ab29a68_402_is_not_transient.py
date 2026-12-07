#!/usr/bin/env python3
"""50c81ab29a68 — a 402 is never retried: the envelope is too big, not the network.

Measured 2026-12-06 in `~/.longrun/data/events.db`: **60 of 60** recent
`model.retry` rows were `HTTP Error 402: Payment Required`, and 5 failover rows
carried the provider's own offer:

    "This request requires more credits, or fewer max_tokens. You requested up to
     32768 tokens, but can only afford 26472."

Root cause: `urllib.error.HTTPError` IS a `URLError`, and 402 had no branch, so
it fell into the transient arm — the harness slept and re-sent the SAME
too-large envelope three times, each doomed to fail identically. The operator saw
it as "the harness keeps retrying": useless work, and a turn that spent its time
on retries instead of answering.

Contract:
  A 402 classifies as `budget`: zero retries, zero backoff — for both the bare
    "Payment Required" and the body that names an affordable size
  B `classify_retry` does NOT read the error body (the later failure message
    must still be able to quote the provider's own words)
  C `_open_with_retry` raises on the FIRST attempt and publishes NO model.retry
  D a 402 is not a quota: no cooldown / no `model.quota` (the model itself is fine)
  E the run ledger attributes it to the PROVIDER, never to the harness

Deterministic and offline: urlopen is mocked; no network, no model.
Run: python3 tests/acceptance/50c81ab29a68_402_is_not_transient.py
"""
import io
import os
import sys
import tempfile
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-v1691-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import rllm            # noqa: E402
from longrun.model import runmetrics      # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


BODY = (b'{"error": {"message": "This request requires more credits, or fewer '
        b'max_tokens. You requested up to 32768 tokens, but can only afford 26472."}}')


def _http_error(code, body=None):
    fp = io.BytesIO(body) if body else None
    return urllib.error.HTTPError("http://127.0.0.1:8080/v1/chat/completions",
                                  code, "E%d" % code, {}, fp)


# ---- A) the classifier -------------------------------------------------------
_bare = rllm.classify_retry(_http_error(402))
check("A1 a bare 402 is `budget` with zero retries and zero backoff",
      _bare.get("disposition") == "budget" and _bare.get("retries") == 0
      and _bare.get("backoff") == 0.0, _bare)
_with_body = rllm.classify_retry(_http_error(402, BODY))
check("A2 a 402 whose body names an affordable size is `budget` too",
      _with_body.get("disposition") == "budget"
      and _with_body.get("retries") == 0, _with_body)
_text_only = rllm.classify_retry("HTTP Error 402: Payment Required")
check("A3 the text-only shape (a logged reason) classifies the same way",
      _text_only.get("disposition") == "budget", _text_only)

# ---- B) the body is left for the operator's message ---------------------------
_err = _http_error(402, BODY)
rllm.classify_retry(_err)
_left = ""
try:
    _left = _err.read().decode("utf-8", "replace")
except Exception:  # noqa: BLE001
    _left = ""
check("B1 classify_retry never consumes the body (the failure message can quote it)",
      "can only afford 26472" in _left, _left[:200])

# ---- C) the retry loop -------------------------------------------------------
events = []
cooldowns = []
_orig_publish = rllm.publish
_orig_urlopen = urllib.request.urlopen
_orig_sleep = rllm.time.sleep
_orig_note = None
try:
    from longrun.model import routing as _routing
    _orig_note = _routing.note_exhausted
    _routing.note_exhausted = lambda *a, **k: cooldowns.append((a, k))
except Exception:  # noqa: BLE001
    _routing = None
rllm.publish = lambda kind, **kw: events.append((kind, kw))
rllm.time.sleep = lambda *_: None


class _Resp(object):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


calls = {"n": 0}


def _fake(req, timeout):
    calls["n"] += 1
    raise _http_error(402)


urllib.request.urlopen = _fake
try:
    try:
        rllm._open_with_retry(object(), 5, model="deepseek:deepseek-flash")
        raised = False
    except urllib.error.HTTPError:
        raised = True
    check("C1 the call raises instead of retrying (one urlopen attempt)",
          raised and calls["n"] == 1, (raised, calls["n"]))
    kinds = [k for k, _ in events]
    check("C2 no model.retry is published for a 402",
          "model.retry" not in kinds, kinds)
    check("D1 a 402 is not a quota: no model.quota, no cooldown",
          "model.quota" not in kinds and not cooldowns, (kinds, cooldowns))
finally:
    urllib.request.urlopen = _orig_urlopen
    rllm.publish = _orig_publish
    rllm.time.sleep = _orig_sleep
    if _orig_note is not None:
        _routing.note_exhausted = _orig_note

# ---- E) the run ledger -------------------------------------------------------
check("E1 the failure is attributed to the PROVIDER, not the harness",
      runmetrics.classify_cause("failed", None,
                                "HTTP Error 402: Payment Required") == "provider",
      runmetrics.classify_cause("failed", None, "HTTP Error 402: Payment Required"))

print("---")
passed = sum(RESULTS)
print("%d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
