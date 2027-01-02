#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Stop really stops: the abort is cleared at TURN START, and Stop reaches the right turn.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a95b6ed6f922 — Stop really stops: the abort is cleared at TURN START, and Stop reaches the right turn.

The reported bug: pressing ■ did not stop the running work. Root cause — `chat_once`
cleared the abort flag AFTER the planner/graph model calls had already run, so a Stop
pressed during that window (the UI shows the turn as running from the first moment) was
silently wiped and the whole turn ran to completion (measured live: abort at t=8s, turn
finished at t=87s with the full answer). Second gap: Stop aborted only the session on
screen, so parallel agents kept the (single-slot) local router busy and "stop" looked
like a no-op — the server therefore keeps the `all` fan-out, which the UI now uses only
as an ESCALATION when nothing on screen is running (2026-12-05: sending `all` on every
press killed a turn the operator had not targeted; `9bcaf9b91ab2` B pins the scoping).

Deterministic, no live server.
"""
import os
import sys
import tempfile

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

TMP = tempfile.mkdtemp(prefix="sf-v442-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(TMP, "threads")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("cfg", "sessions", "graphs", "threads"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import steering   # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read(path):
    with open(os.path.join(REPO, path), "r", encoding="utf-8") as f:
        return f.read()


def _fn(src, header):
    """The body of a top-level `def header` up to the next top-level `def`/`class`."""
    i = src.index(header)
    rest = src[i:]
    out = [rest.splitlines()[0]]
    for ln in rest.splitlines()[1:]:
        if ln[:1] not in (" ", "\t", "") and (ln.startswith("def ") or ln.startswith("class ")
                                              or ln.startswith("@")):
            break
        out.append(ln)
    return "\n".join(out)


AG = _read("src/longrun/agent/agent.py")
HTTP = _read("src/longrun/core/httpapi.py")
V02 = _read("src/longrun/core/api_v02.py")
IDX = _read_spa(REPO)

# ---- 1. the abort primitive ---------------------------------------------------
steering.push_abort("s1")
check("1a push_abort flags the session", steering.is_aborted("s1") is True)
steering.clear_abort("s1")
check("1b clear_abort drops the flag", steering.is_aborted("s1") is False)

# ---- 2. the clear moved to TURN START (not after the planner) -----------------
co = _fn(AG, "def chat_once(")
check("2a chat_once no longer clears a pending abort (it ran after the planner)",
      "clear_abort(" not in co, [l for l in co.splitlines() if "clear_abort" in l][:1])
check("2b the stream turn clears the STALE abort at turn start",
      'clear_stale_abort(sess["id"], time.time())' in HTTP)
check("2c the sync /api/chat turn clears it at turn start too",
      HTTP.count('clear_stale_abort(sess["id"], time.time())') >= 2,
      HTTP.count('clear_stale_abort(sess["id"], time.time())'))
check("2d the in-process MCP chat clears it at turn start",
      'clear_stale_abort(sess["id"], time.time())' in V02)
check("2e the planner call is abortable (a Stop kills it, not waits for it)",
      'cancel=(lambda: is_aborted(sess["id"]) or (' in HTTP
      and "_goal_mode and _goal_started is not None" in HTTP
      and "time.time() - _goal_started >= _goal_wall_secs" in HTTP)

# ---- 3. Stop: the session on screen first, then the panic fan-out -------------
check("3a /api/chat/abort supports all=true over the ACTIVE registry",
      'if body.get("all") or qs.get("all"):' in HTTP and "for _s in sids:" in HTTP)
check("3b it aborts every registered session id",
      "sids = list(events.active_sessions())" in HTTP)
# 2026-12-05 (operator: "architect si è interrotto bruscamente … non deve fermarsi"):
# sending `all` on EVERY press made the button a guillotine — a Stop meant for the
# session on screen killed turns in other sessions too (measured event `chat.abort
# {session:null, all:2}` at 00:18:32 while the architect turn was still editing files).
# The UI Stop now aborts the session ON SCREEN and keeps `all` as its escalation for
# when nothing on screen is running; the server-side panic path stays exactly what 3a/3b
# pin. `9bcaf9b91ab2` B pins the scoping and the escalation together.
check("3c the UI Stop targets the on-screen session, `all` being its escalation",
      'api("POST", "/api/chat/abort", { session: sessionId })' in IDX
      and 'api("POST", "/api/chat/abort", { all: true })' in IDX)
check("3d the composer button routes to Stop while busy (3ad88eb3e52e: only with an empty draft)",
      "function sendOrStop() { if (composerBusy() && !composerDraft()) stopRun(); else send(); }" in IDX)
# 2026-12-05: this check pinned the OLD contract — "with no chat focused, refuse and
# do nothing". That is no longer the behaviour, and the new one is deliberately
# BETTER: with nothing on screen running, Stop escalates to the server's `all`
# fan-out so a stuck GPU is still freed. The safety property the old check existed
# for is unchanged and is what this pins now: Stop never sends `all` as a BLIND
# default — `all` is reachable only behind the `onScreen` decision, and the
# on-screen path names the session. (9bcaf9b91ab2 B1/B2 pin the same pair.)
_stop_body = IDX[IDX.index("function stopRun()"):IDX.index("/* JAG-431o")]
check("3e Stop reaches `all` only through the onScreen decision, never blind",
      "const onScreen = composerBusy();" in _stop_body
      and "if (onScreen)" in _stop_body
      and 'session: sessionId' in _stop_body
      and _stop_body.index("if (onScreen)") < _stop_body.index('{ all: true }'))
check("3f the Stop icon resets from server turn state, not a lingering EventSource",
      "function composerBusy() { return !!(sessionId && runningSessions[sessionId]); }" in IDX)
_feed_done = IDX.split('es.addEventListener("chat.done", e => {', 1)[1].split(
    'es.addEventListener("graph.node.added"', 1)[0]
check("3g server turn completion clears Stop state even if stream cleanup lags",
      "setRunning(d.session, false)" in _feed_done)

print("---")
okc = sum(results)
print("\nv442: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
