#!/usr/bin/env python3
"""3a9db7030e7d — a steered queue message leaves the queue: publish() never takes `kind=`.

WHY (live 2026-12-26, operator: "If i force message sent in queqe by arrow so
tonsteer it it doesnt desiappear from the queqe list"). The WebUI ⇢ button POSTs
`/api/chat/steer` with `kind=steer_redirect` while a turn runs. The BUSY branch
called:

    publish("chat.steer", session=sid, text=text, queued=depth, id=steer_id,
            kind=_kind)                                    # httpapi.py

but `events.publish(kind, **data)` owns `kind` as its FIRST positional parameter
(the event's OWN kind). The duplicate raised, per request, in the service log:

    TypeError: publish() got multiple values for argument 'kind'

so the route answered 500. The client (`05-transcript.js` `steerNow`) re-queues the
chip on any `r.error`, so the message the operator had just steered STAYED in the
queue — exactly the screenshot ("2 waiting to send" with the steered chip still
there). Same lesson as `api_v02` `_publish(..., doc_kind=...)` (2026-11-16).

Deterministic, no live server: the ACTUAL argument lists of every `publish(...)`
call are read from the source (AST) and BOUND against the ACTUAL `events.publish`
signature, so a re-introduced `kind=` fails at bind exactly as it failed at runtime.

Run: python3 tests/acceptance/3a9db7030e7d_a_steered_queue_message_leaves_the_queue_and_publish_never_takes_a_kind_kwarg.py
"""
import ast
import inspect
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-v3a9d-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.core import events as _events   # noqa: E402

# ---- A. the contract that turns `kind=` into a landmine ----------------------
_sig = inspect.signature(_events.publish)
_params = list(_sig.parameters)
check("A1 events.publish owns `kind` as its FIRST parameter (the event's own kind)",
      bool(_params) and _params[0] == "kind", _params)

_raised = None
try:
    _events.publish("probe.kind", kind="boom")
except TypeError as exc:
    _raised = str(exc)
check("A2 passing `kind=` to publish raises TypeError (never silently stored)",
      _raised is not None and "kind" in (_raised or ""), _raised)

# ---- B. no publish(...) call in httpapi passes a colliding `kind=` ----------
_http_src = _read("src/longrun/core/httpapi.py")
_calls = [n for n in ast.walk(ast.parse(_http_src))
          if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
          and n.func.id == "publish"]
check("B1 httpapi calls publish(...) at all (the surface under test exists)",
      len(_calls) >= 1, len(_calls))

# a `kind=` keyword collides ONLY when a positional also fills the envelope slot
_offenders = [n.lineno for n in _calls
              if n.args and any(kw.arg == "kind" for kw in n.keywords)]
check("B2 NO httpapi publish(...) call passes a colliding `kind=` keyword",
      not _offenders, "offending lines: %s" % _offenders)

# ground truth: bind every REAL argument list against the REAL signature
_unbindable = []
_checked = 0
for n in _calls:
    if any(isinstance(a, ast.Starred) for a in n.args) \
            or any(kw.arg is None for kw in n.keywords):
        continue
    _checked += 1
    args = [object() for _ in n.args]
    kwargs = {kw.arg: object() for kw in n.keywords if kw.arg}
    try:
        _sig.bind(*args, **kwargs)
    except TypeError as exc:
        _unbindable.append((n.lineno, str(exc)))
check("B3 every httpapi publish(...) call BINDS against events.publish (no duplicate kind)",
      not _unbindable, _unbindable)
check("B4 the bind scan actually inspected the calls (not vacuous)",
      _checked >= 1, _checked)

# ---- C. the steer route: response contract kept, event payload harmonised ----
_i = _http_src.index('if path == "/api/chat/steer":')
_j = _http_src.index('if path == "/api/chat/abort":', _i)
_block = _http_src[_i:_j]
check("C1 the BUSY steer branch still announces chat.steer",
      'publish("chat.steer", session=sid' in _block)
check("C2 the inject-time chat.steer rides the SAME `redirect` flag as the drain event",
      'redirect=(_kind == "steer_redirect")' in _block)
check("C3 the HTTP response KEEPS `kind` (the API contract 2afeb5909a01 pins)",
      '"kind": _kind})' in _block)

# ---- D. cross-check: the drain-time chat.steer speaks the same vocabulary ----
_agent = _read("src/longrun/agent/agent.py")
# 2026-12-27: the redirect branch now also carries the sender (`sender=`,
# `sender_session=`), so the exact-string form has an extra suffix. Whitespace-
# normalised, the SAME call must still pass `redirect=True` AND carry the sender,
# so removing `redirect=True` from that branch fails here as it always did.
_agent_flat = " ".join(_agent.split())
check("D1 the drain-time chat.steer also speaks `redirect` and carries the sender",
      'on_event("chat.steer", session=sid, text=txt, applied=True, redirect=True, '
      'sender=_snd_id, sender_session=_snd_id)' in _agent_flat)

print("---")
okc = sum(RESULTS)
print("\nv3a9d: %d/%d PASS" % (okc, len(RESULTS)))
sys.exit(0 if okc == len(RESULTS) else 1)
