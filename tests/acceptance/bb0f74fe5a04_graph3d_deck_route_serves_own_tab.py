#!/usr/bin/env python3
"""bb0f74fe5a04 — `/graph3d` serves the 3D map's OWN TAB, and fails honestly.

The 3D codebase map (24-graph3d.js) has two entry points: an overlay inside the SPA,
and its own full-page deck. The deck is a NEW route in `httpapi.do_GET`, added beside
the existing `/console` and `/orbit` shells — so it needs the same three guarantees
those have, and this test is the one that holds them:

  A  `GET /graph3d` answers 200 `text/html` and the body really is the deck: it names
     graph3d and loads `/assets/app/24-graph3d.js` (a page that forgot the module
     would render an empty black rectangle and look like a broken feature);
  B  the route is reachable WITHOUT the API token, exactly like `/console` — the deck
     holds no secrets, and the data it fetches underneath stays auth-gated. A route
     that demanded a token in the URL would put the operator's bearer in a tab's
     address bar and in the browser history;
  C  a MISSING deck file is a 404 JSON, never a 500 traceback or an empty 200. The
     file is temporarily renamed to prove it (the sibling `/console` route has the
     same `except FileNotFoundError` branch, and an untested error branch is the one
     that ships broken).

Deterministic: a real `httpapi.Handler` on an ephemeral loopback port, isolated temp
dirs, no model, no router, no network.
Run: python3 tests/acceptance/bb0f74fe5a04_graph3d_deck_route_serves_own_tab.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-g3d-")
atexit.register(lambda: shutil.rmtree(_tmp, ignore_errors=True))

# Isolate BEFORE importing: the paths are read at import time.
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _key in ("DATA_HOME", "DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR",
             "EDITS_DIR", "RUNS_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR",
             "SKILLS_DIR", "PLUGINS_DIR"):
    _p = os.path.join(_tmp, _key.lower())
    os.makedirs(_p, exist_ok=True)
    os.environ["LONGRUN_" + _key] = _p
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(_tmp, "prices.json")
sys.path.insert(0, os.path.join(REPO, "src"))

# The documented order (httpapi's docstring): `server` first, which binds `httpapi`
# at its bottom against a fully-populated module.
from longrun.core import server, httpapi  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


TOKEN = "g3d-token"
httpapi.AUTH_TOKEN = TOKEN
httpapi._sf_server.AUTH_TOKEN = TOKEN
httpapi.ensure_dirs()
_srv = ThreadingHTTPServer(("127.0.0.1", 0), httpapi.Handler)
_host, _port = _srv.server_address
threading.Thread(target=_srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % _port


def get(path, token=None):
    """GET `path`; `token=None` sends NO Authorization header (the public route)."""
    headers = {"Authorization": "Bearer " + token} if token else {}
    req = urllib.request.Request(BASE + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace"), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), e.headers.get("Content-Type", "")


DECK = os.path.join(REPO, "webui", "graph3d.html")

# ---- A: the route serves the deck, with the module tag ----------------------
check("A0 the deck file exists in the tree", os.path.isfile(DECK), DECK)
_st, _body, _ct = get("/graph3d", TOKEN)
check("A1 GET /graph3d -> 200", _st == 200, _st)
check("A2 it is served as HTML", "text/html" in _ct, _ct)
check("A3 the body names graph3d", "graph3d" in _body.lower(), _body[:120])
check("A4 it loads the panel module", "/assets/app/24-graph3d.js" in _body, _body[:200])
check("A5 it mounts the panel (not just a blank page)",
      "graph3dMount" in _body, _body[-200:])

# `/graph3d.html` is the same route (the /console + /console.html convention).
_st2, _body2, _ct2 = get("/graph3d.html", TOKEN)
check("A6 /graph3d.html is the same deck", _st2 == 200 and _body2 == _body, _st2)

# ---- B: the deck is PUBLIC, like /console (no token in the URL) -------------
_st3, _body3, _ = get("/graph3d")
check("B1 GET /graph3d without a token still serves the deck (public shell)",
      _st3 == 200 and "/assets/app/24-graph3d.js" in _body3, _st3)

# The DATA underneath stays gated — that is what makes the public shell safe.
_st4, _, _ = get("/api/codebase/files")
check("B2 the data route it reads stays auth-gated", _st4 in (401, 403), _st4)

# ---- C: a MISSING deck is a 404 JSON, never a 500 or an empty 200 ----------
_moved = DECK + ".hidden-for-test"
try:
    os.rename(DECK, _moved)
    _st5, _body5, _ct5 = get("/graph3d", TOKEN)
    check("C1 a missing deck answers 404", _st5 == 404, _st5)
    check("C2 the 404 body is JSON naming the deck",
          "graph3d" in _body5 and "missing" in _body5, _body5[:120])
    try:
        json.loads(_body5)
        _is_json = True
    except ValueError:
        _is_json = False
    check("C3 the 404 body parses as JSON (not a traceback)", _is_json, _body5[:120])
finally:
    os.rename(_moved, DECK)
_st6, _body6, _ = get("/graph3d", TOKEN)
check("C4 the deck is restored after the check", _st6 == 200 and "graph3d" in _body6.lower(),
      _st6)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
