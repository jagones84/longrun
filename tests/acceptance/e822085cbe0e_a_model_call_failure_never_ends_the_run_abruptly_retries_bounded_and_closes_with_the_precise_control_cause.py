#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a model/provider failure never ends a run abruptly: it retries a) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""e822085cbe0e — a model/provider failure never ends a run abruptly: it retries a
bounded number of times and closes with the PRECISE control cause (J16.1 B).

WHY (measured): a provider credit/quota error raised out of `chat_once` and killed
the whole turn (J14: A3 died and the run stopped); a malformed placeholder call
ended it the same way (J15). The turn must stay alive: each failed round is
surfaced with the call, the classified error code and the reason, retryable
failures are retried up to `runtime.model_error_retries`, and a non-retryable
disposition (quota/auth/budget) is NOT retried — the turn then closes with a
resumable message naming the cause, never a bare exception.

Deterministic: temp dirs, scripted stream, no model, no network, no server.
Run: python3 tests/acceptance/e822085cbe0e_a_model_call_failure_never_ends_the_run_abruptly_retries_bounded_and_closes_with_the_precise_control_cause.py
"""
import atexit
import os
import shutil
import sys
import tempfile
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-moderr-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
for key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
            "RUNS_DIR", "THREADS_DIR", "COSTS_DIR", "ROLES_DIR", "GOALS_DIR"):
    p = os.path.join(TMP, key.lower())
    os.makedirs(p, exist_ok=True)
    os.environ["LONGRUN_" + key] = p
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OPTIMIZER"] = "0"
os.environ["LONGRUN_OFFLINE"] = "1"
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


from longrun.tools import registry  # noqa: E402
registry._external_tools = lambda: {}
from longrun.core import server      # noqa: E402  (breaks the import cycle)
from longrun.agent import agent as A  # noqa: E402
from longrun.model import runmetrics  # noqa: E402

# ---- source contract: the raise is gone, the retry + cause are there -------
src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
           encoding="utf-8").read()
seg = src[src.index("J16.1 (B): a model/provider failure is NOT the end"):]
check("A1 the failed model round publishes model.error with code + reason",
      'publish("model.error"' in seg and "code=_m_code" in seg
      and "error=_m_reason" in seg)
check("A2 the failed round is surfaced as a retry-typed harness note",
      '"The model call FAILED (%s)' in seg and "the run continues" in seg)
check("A3 the retry is bounded by runtime.model_error_retries",
      'model_error_retries' in src and '_model_err_cap' in src)
check("A4 a doomed disposition is not retried (quota/auth/budget)",
      "_m_retryable = _m_disp in" in seg)
check("A5 the terminal close names the control cause and stays resumable",
      '_kg_stop_reason = "model_error"' in seg and "the session is resumable" in seg)
check("A6 no bare `raise` remains in the model-call except (old abrupt path)",
      "bookkeeping must never mask the failure\n                pass\n            raise" not in src)

# ---- live: a retryable failure retries, then closes with the cause ---------
STATE = {"calls": 0, "injects": []}


def boom_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
    STATE["calls"] += 1
    raise RuntimeError("503 service unavailable")


server.stream_with_fallback = boom_stream
server.api_v02.gated_call = lambda *a, **k: {"status": "executed", "observation": "",
                                            "result": {"ok": True}}
events = []
_pub = []
_orig_publish = A.publish
A.publish = lambda kind, **d: _pub.append((kind, d))
try:
    reply, model_used = server.chat_once(
        {"id": "sess-moderr", "messages": [], "workspace": TMP}, "do the thing",
        model="mock", on_delta=lambda c, t: None,
        on_event=lambda kind, **d: events.append((kind, d)))
    raised = None
except Exception as exc:  # noqa: BLE001 — the defect UNDER test
    raised = exc
    reply = ""

A.publish = _orig_publish
check("B1 chat_once does NOT raise out on a model failure", raised is None, repr(raised))
_merr = [d for k, d in _pub if k == "model.error"]
check("B2 model.error frames were published with the classified code",
      bool(_merr) and all(d.get("code") for d in _merr), _merr)
_retries = [d for d in _merr if d.get("retry")]
_bounded = int((registry.load_config() or {}).get("runtime", {})
               .get("model_error_retries", 2))
check("B3 a retryable 503 is retried EXACTLY the configured bound (1 + cap calls)",
      len(_retries) == max(0, _bounded) and STATE["calls"] == 1 + max(0, _bounded),
      (len(_retries), STATE["calls"], _bounded))
check("B4 every retry frame named an attempt and the bound",
      all(d.get("attempt") and d.get("of") is not None for d in _retries), _retries)
check("B5 the closing reply names the control cause and the retry count",
      "The model call failed" in str(reply) and "Retried" in str(reply), reply)
_rec = runmetrics.get("sess-moderr") or {}
check("B6 the run ledger closes with stop_reason=model_error (classified model)",
      _rec.get("stop_reason") == "model_error"
      and _rec.get("failure_cause") == "model", _rec)
_retry_notes = [d for k, d in events
                if k == "harness.inject" and d.get("inject_kind") == "retry"]
check("B7 a retry harness note reached the model with the code and reason",
      any("The model call FAILED" in str(d.get("text") or "") for d in _retry_notes),
      [str(d.get("text"))[:120] for d in _retry_notes])

# ---- live: a NON-retryable disposition is not retried ----------------------
STATE["calls"] = 0


def quota_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
    STATE["calls"] += 1
    raise urllib.error.HTTPError("https://provider.invalid/v1", 403, "Forbidden", {}, None)


server.stream_with_fallback = quota_stream
events2 = []
_pub2 = []
_orig_publish2 = A.publish
A.publish = lambda kind, **d: _pub2.append((kind, d))
try:
    reply2, _m2 = server.chat_once(
        {"id": "sess-moderr-quota", "messages": [], "workspace": TMP}, "do it",
        model="mock", on_delta=lambda c, t: None,
        on_event=lambda kind, **d: events2.append((kind, d)))
except Exception as exc:  # noqa: BLE001
    reply2 = "RAISED %r" % (exc,)
A.publish = _orig_publish2
check("C1 a 403 is NOT retried: exactly ONE model call, then the classified close",
      STATE["calls"] == 1, STATE["calls"])
# the classifier must see the HTTPError itself (`.code`), never a stringified copy:
# handing it str(exc) lost the status and made a doomed 402/403 retryable.
from longrun.model import rllm as _RLLM  # noqa: E402
_http = urllib.error.HTTPError("https://p.invalid/v1", 403, "Forbidden", {}, None)
check("C3 classify_retry reads the status off the exception object",
      (_RLLM.classify_retry(_http) or {}).get("disposition") == "fatal",
      _RLLM.classify_retry(_http))
_quota = urllib.error.HTTPError("https://p.invalid/v1", 402, "Payment Required", {}, None)
check("C4 a 402 budget failure is never retryable (no doomed retry loop)",
      (_RLLM.classify_retry(_quota) or {}).get("disposition") == "budget")
check("C2 the turn still closed with a message naming the cause, never a raise",
      "The model call failed" in str(reply2), reply2)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
