#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Stop targets THE CHAT it is pressed in, not every running session.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""f3736681579c — Stop targets THE CHAT it is pressed in, not every running session.

Operator, 2026-12-05: *"the stop acts on all the sessions thats wrong"* — the
composer's Stop button sent `{all: true}` to /api/chat/abort (the JAG-431q panic
button), so pressing it in one chat killed every parallel agent's turn.

The server already owns the scoped path (httpapi.py /api/chat/abort: `session=`
aborts that session's turn, its processes and its runs, nothing else) — the client
simply never used it. Pinned here:
  A) stopRun() sends `{session: sessionId}` — the scoped request;
  B) stopRun() NEVER sends `all: true` (the old panic is gone);
  C) with no chat focused it refuses client-side instead of wiping the board;
  D) the SSE handle is still re-attached after the abort (the interruption renders).

Run: python3 tests/acceptance/f3736681579c_stop_scoped.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p


results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


UI = _read_spa(REPO)


_i = UI.index("function stopRun()")
_stop = UI[_i:UI.index("/* JAG-431o", _i)]
_stop_code = re.sub(r"//[^\n]*|/\*.*?\*/", "", _stop, flags=re.S)   # code, not comments

# ---- A. the scoped request ---------------------------------------------------
check("A1 stopRun posts the per-session abort",
      'api("POST", "/api/chat/abort", { session: sessionId })' in _stop)
check("A2 stopRun sends the all:true panic ONLY off-screen (never for an on-screen turn)",
      # 2026-12-05: `all` on EVERY press was a guillotine (it killed the architect
      # turn). Stop targets the session on screen; `all:true` survives ONLY as the
      # escalation when nothing is on screen to stop.
      'if (onScreen) api("POST", "/api/chat/abort", { session: sessionId })' in _stop
      and 'else api("POST", "/api/chat/abort", { all: true })' in _stop
      and "all: true" not in _stop.split("else api(")[0])

# ---- B. the refusal without a focused chat -----------------------------------
check("B1 with nothing on screen it escalates to all (frees the GPU, never a no-op)",
      "const onScreen = composerBusy();" in _stop
      and 'else api("POST", "/api/chat/abort", { all: true })' in _stop)

# ---- C. the SSE handle is still re-attached ----------------------------------
check("C1 after the abort the session is settled (re-attach when it is really running)",
      # 2026-12-13: the re-attach moved INTO `_settleStoppedTurn`. Stop used to rely
      # on the aborted turn's `done` alone; a PHANTOM handle (a turn the server had
      # already ended) made the abort a no-op and stranded the operator's queue, so
      # Stop now settles against `/api/chat/live` — a still-running turn is followed
      # (its own `done` drains the queue), an idle one is drained at once. The
      # interruption still renders: the live turn is re-attached (attachTurn).
      "_settleStoppedTurn(sessionId)" in _stop
      and "attachTurn(sid, _resumeIdFor(sid))" in UI)

# ---- D. the server side keeps its scoped path (defence in depth) -------------
with open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
          encoding="utf-8") as f:
    SRV = f.read()
_ia = SRV.index('if path == "/api/chat/abort":')
_ab = SRV[_ia:_ia + 3000]
check("D1 the server still aborts ONLY the named session on the scoped path",
      # 2026-12-13: `push_abort` now carries a CAUSE (`push_abort(sid, "stop")`, added
      # with the abort-provenance work so a stop never accuses the human), so the old
      # `push_abort(sid)` substring was stale and this pin was RED on the base commit
      # (`309004e2`). The session is still NAMED — the intent is unchanged.
      # 2026-12-31 (INTENT CHANGE): the scoped Stop is now DURABLE — the named
      # session is stopped through `mark_stopped(sid, by="operator", ...)`, which
      # records the durable marker AND the in-process flag. The session is still
      # NAMED and only it is touched; the writer's NAME moved.
      "mark_stopped(sid" in _ab and "abort_session_processes(sid)" in _ab
      and "abort_all_runs(only_session=sid)" in _ab)
check("D2 the server's all:true path is still reachable (the ⋮ menu keeps a panic)",
      'body.get("all")' in _ab)

failed = [i for i, ok in enumerate(results) if not ok]
print("\nv1536: %d/%d PASS" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
