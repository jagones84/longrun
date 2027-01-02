#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a panel's data failure never freezes the UI.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""97550aab010f — a panel's data failure never freezes the UI.

Source (operator, 2026-12-26): the WebUI sat frozen after the 13:56 service
restart and the sessions rail read as "all sessions massacred", while every
session file sat intact on disk. Measured cause: `api()` issued fetches with
NO timeout — on a single-GIL server stalled by load or a restart, a fetch can
pend forever (never resolves, never rejects), so `_loadSessionsOnce` never
completed, the JAG-499 error card never painted, and the rail stayed blank
with no retry until a manual reload.

Contract:
  A) api() bounds EVERY call with an AbortController timeout (the tokenState
     pattern from 03-pwa.js), clearTimeout in a finally, opts.timeoutMs /
     opts.signal honoured — no caller can hang the app on a stalled request;
  B) a sessions load in flight over an EMPTY rail paints a loading card, so a
     blank rail always means loading or error, never a silent void;
  C) EVERY failure exit of _loadSessionsOnce (throw, error payload, malformed
     payload) goes through _sessionsLoadFailed: error card + an automatic
     backoff retry that re-enters loadSessions() — recovery needs no human;
  D) an auth rejection never schedules a retry (retry cannot fix a token);
  E) the first success calls _sessionsLoadRecovered (backoff state reset).

Deterministic: static contract on the SPA sources. No server, no model, no net.
Run: python3 tests/acceptance/97550aab010f_a_panel_data_failure_never_freezes_the_ui.py
"""
import io as _io
import os
import re as _re

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string."""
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


results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO)


def fn(name, src=None):
    src = ui if src is None else src
    at = src.find("function " + name)
    if at < 0:
        return ""
    end = src.find("\n}\n", at)
    return src[at:end] if end > at else src[at:at + 4000]


API = fn("api")
check("A1 api() creates an AbortController when the caller gave no signal",
      "new AbortController()" in API and "_o.signal" in API, API[:160])
check("A2 api() arms the abort with a bounded default timeout",
      "API_TIMEOUT_MS" in API and "setTimeout(() => _ctl.abort(), _ms)" in API)
check("A3 api() clears the timer in a finally (no leaked timers on success)",
      "finally" in API and "clearTimeout(_timer)" in API)
check("A4 api() honours opts.timeoutMs and never forwards it to fetch",
      "_o.timeoutMs" in API and "delete _o.timeoutMs" in API)
check("A5 the default timeout is a single named constant",
      ui.count("const API_TIMEOUT_MS = 20000;") == 1)

LOAD = fn("_loadSessionsOnce")
check("B1 _loadSessionsOnce paints the loading card over an empty rail before fetching",
      "_sessionsLoadingCard()" in LOAD
      and LOAD.find("_sessionsLoadingCard()") < LOAD.find('api("GET", "/api/sessions")'))
check("B2 the loading card is a textContent card (no markup injection)",
      "Loading sessions" in fn("_sessionsLoadingCard")
      and "textContent" in fn("_sessionsLoadingCard")
      and "innerHTML" not in fn("_sessionsLoadingCard"))

check("C1 all three failure exits route through _sessionsLoadFailed",
      LOAD.count("_sessionsLoadFailed(") == 3, LOAD.count("_sessionsLoadFailed("))
check("C2 no failure exit calls sessionErrorCard directly any more",
      "sessionErrorCard(" not in LOAD)
FAILED = fn("_sessionsLoadFailed")
check("C3 _sessionsLoadFailed paints the error card AND schedules the retry",
      "sessionErrorCard(error)" in FAILED and "setTimeout" in FAILED
      and "loadSessions()" in FAILED, FAILED[:160])
check("C4 the retry backs off and is capped (3s doubling, 30s ceiling)",
      "Math.min(3000 * Math.pow(2, _sessRetryN - 1), 30000)" in FAILED)
check("C5 a second failure while a retry is pending never stacks timers",
      "if (_sessRetryTimer) return;" in FAILED)

check("D1 an auth rejection never schedules a retry",
      "/unauthorized|401|forbidden/i" in FAILED
      and FAILED.find("/unauthorized|401|forbidden/i") < FAILED.find("_sessRetryN += 1"))

check("E1 the first success resets the backoff state",
      "_sessionsLoadRecovered();" in LOAD
      and LOAD.find("_sessionsLoadRecovered();") > LOAD.find("Array.isArray(out.sessions)"))
check("E2 _sessionsLoadRecovered clears any pending retry timer",
      "clearTimeout(_sessRetryTimer)" in fn("_sessionsLoadRecovered"))

# ---------------- F: the service worker's shell fetch is bounded too --------
# The document itself loads THROUGH the worker's network-first handler; an
# unbounded fetch there wedges the navigation before any page JS can run.
SW = ""
_sw_path = os.path.join(REPO, "webui", "sw.js")
if os.path.exists(_sw_path):
    with _io.open(_sw_path, encoding="utf-8") as _f:
        SW = _f.read()
FETCH_H = SW[SW.find('addEventListener("fetch"'):]
check("F1 the worker's shell fetch carries an AbortController timeout",
      "new AbortController()" in FETCH_H and "setTimeout(() => _ctl.abort(), 10000)" in FETCH_H)
check("F2 the abort lands in the existing cache-fallback catch",
      "catch (_)" in FETCH_H and "caches.match(req)" in FETCH_H
      and 'req.mode === "navigate"' in FETCH_H)
check("F3 the worker still never intercepts the API",
      'url.pathname.startsWith("/api/")' in FETCH_H)

print("---")
ok = sum(results)
print("\n97550aab010f: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
