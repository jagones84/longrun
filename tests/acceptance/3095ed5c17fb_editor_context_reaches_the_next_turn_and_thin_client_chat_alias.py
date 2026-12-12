#!/usr/bin/env python3
"""3095ed5c17fb — the client EDITOR's live view reaches the next turn, a thin
client can post one message to one session, and every cap is CONFIG.

WHY: the local VS Code extension (`MyRepos/longrun-vscode`) sends a selection with
`POST /api/sessions/<sid>/chat` — a route Longrun never had (404), and the server had
no way at all to accept the editor's cursor, range or diagnostics. Measured
2026-12-12 against `httpapi.do_POST`: no `/chat` suffix route, no editor context.

Second measurement the same day (operator: "numbers hardcoded, not config/WebUI
selectable? Wrong!"): the first cut had the TTL and the caps as module constants.
They now live in `config/editor_context.yaml`, editable in Settings ▸ Harness
(`/api/settings` section), and the loader is hot.

Contract pinned here:
  A  POST /api/context/editor stores one normalized slot per session (auth, sid and
     shape validated, selection and diagnostics capped BY CONFIG);
  B  agent.user_turn_context carries that slot in the NEXT user turn (never the
     system prompt), skips a byte-identical repeat, and the configured TTL retires it;
  C  DELETE drops it;
  D  POST /api/sessions/<sid>/chat reaches the SAME /api/chat handler (message
     required, malformed sid refused, a deleted sid is the handler's own 404);
  E  the caps are a WebUI-settable config section, and a save is LIVE.

Deterministic: real `httpapi.Handler` on an ephemeral loopback port, isolated temp
dirs, no model, no router, no network.
Run: python3 tests/acceptance/3095ed5c17fb_editor_context_reaches_the_next_turn_and_thin_client_chat_alias.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-editorctx-")
atexit.register(lambda: shutil.rmtree(_tmp, ignore_errors=True))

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

from longrun.core import server, httpapi  # noqa: E402
from longrun.core import settings  # noqa: E402
from longrun.agent import agent, editorctx  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- E0: the SHIPPED file carries the documented defaults (no code constants) ---
_shipped = editorctx.cfg()
check("E0 the shipped config carries every default",
      _shipped == {"ttl_secs": 900, "max_selection_chars": 8000,
                   "max_diagnostics": 30, "max_file_chars": 400,
                   "max_message_chars": 300}, _shipped)

TOKEN = "sf-editorctx-token"
httpapi.AUTH_TOKEN = TOKEN
httpapi._sf_server.AUTH_TOKEN = TOKEN
httpapi.ensure_dirs()
_srv = ThreadingHTTPServer(("127.0.0.1", 0), httpapi.Handler)
_host, _port = _srv.server_address
threading.Thread(target=_srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % _port


def _req(method, path, body=None, auth=True):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = "Bearer " + TOKEN
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw or "{}")
        except ValueError:
            return e.code, {"raw": raw}


def post(path, body=None, auth=True):
    return _req("POST", path, body if body is not None else {}, auth=auth)


def get(path, auth=True):
    return _req("GET", path, auth=auth)


def delete(path, auth=True):
    return _req("DELETE", path, auth=auth)


SESS = server.get_or_create_session("sf-editorctx")
SID = SESS["id"]
SID_Q = urllib.parse.quote(SID, safe="")

PAYLOAD = {
    "session": SID,
    "file": "src/longrun/agent/editorctx.py",
    "language": "python",
    "start_line": 10,
    "end_line": 24,
    "selection": "def block(sid):\n    return get(sid)",
    "diagnostics": [
        {"line": 12, "severity": "error", "message": "undefined name", "source": "pyright"},
        {"line": 20, "severity": "warning", "message": "unused", "source": "ruff"},
    ],
    "reason": "cursor in the selection command",
}

# ---- E: the caps are a Settings section, are editable, and apply at once --------
st, body = get("/api/settings")
_secs = [s for s in (body.get("sections") or [])
         if s.get("file") == "editor_context.yaml"]
check("E1 /api/settings carries the editor-context section in Settings ▸ Harness",
      st == 200 and len(_secs) == 1 and _secs[0].get("panel") == "harness",
      "status=%s sections=%s" % (st, [(s.get("file"), s.get("panel")) for s in _secs]))
check("E2 the section declares all five caps",
      set(f.get("path") for f in (_secs[0].get("fields") if _secs else [])) ==
      {"ttl_secs", "max_selection_chars", "max_diagnostics",
       "max_file_chars", "max_message_chars"},
      _secs[0].get("fields") if _secs else None)

# Point the loader at a private config pair so this test never writes the repo.
CFGDIR = os.path.join(_tmp, "cfg")
os.makedirs(CFGDIR, exist_ok=True)
_BASE_CFG = os.path.join(CFGDIR, "editor_context.yaml")
_OVERLAY = os.path.join(CFGDIR, "editor_context.local.yaml")
with open(_BASE_CFG, "w", encoding="utf-8") as _f:
    _f.write("ttl_secs: 90\nmax_selection_chars: 240\nmax_diagnostics: 2\n"
             "max_file_chars: 80\nmax_message_chars: 50\n")
editorctx._PATH, editorctx._LOCAL_PATH = _BASE_CFG, _OVERLAY
editorctx.cfg(reload=True)
settings.EDITOR_OVERLAY = _OVERLAY

st, body = post("/api/settings", {"file": "editor_context.yaml",
                                 "values": {"ttl_secs": 300, "max_selection_chars": 280,
                                            "max_diagnostics": 3,
                                            "max_file_chars": 90,
                                            "max_message_chars": 60}})
check("E3 a Settings save is accepted", st == 200 and body.get("ok"), body)
check("E4 a Settings save is LIVE for the next payload (no restart)",
      editorctx.cfg()["ttl_secs"] == 300
      and editorctx.cfg()["max_selection_chars"] == 280
      and editorctx.cfg()["max_diagnostics"] == 3,
      editorctx.cfg())

# ---- A: the route validates and stores --------------------------------------
st, body = post("/api/context/editor", PAYLOAD, auth=False)
check("A1 no token is 401", st == 401, "status=%s" % st)

st, body = post("/api/context/editor", {"file": "x.py"})
check("A2 a missing session is 400 session required",
      st == 400 and body.get("error") == "session required", "status=%s body=%s" % (st, body))

st, body = post("/api/context/editor", {"session": "../../etc/passwd", "file": "x.py"})
check("A3 a malformed session is 400 bad session id",
      st == 400 and body.get("error") == "bad session id", "status=%s body=%s" % (st, body))

st, body = post("/api/context/editor", {"session": SID, "selection": "no file"})
check("A4 a missing file is 400", st == 400 and "file" in str(body.get("error")),
      "status=%s body=%s" % (st, body))

st, body = post("/api/context/editor",
                {"session": SID, "file": "x" * 200})
check("A5 a path over the CONFIGURED cap is refused",
      st == 400 and "file too long" in str(body.get("error")),
      "status=%s body=%s" % (st, body))

st, body = post("/api/context/editor", PAYLOAD)
check("A6 a valid payload is 200 and names the file",
      st == 200 and body.get("ok") and body.get("file") == PAYLOAD["file"],
      "status=%s body=%s" % (st, body))

st, body = get("/api/context/editor?session=" + SID_Q)
_state = body.get("state") or {}
check("A7 GET reports presence, the range and the configured TTL",
      st == 200 and body.get("present") is True
      and _state.get("start_line") == 10 and _state.get("end_line") == 24
      and 0 < int(body.get("expires_in") or 0) <= 300,
      "status=%s body=%s" % (st, body))

# caps: 9000 chars of selection, 50 diagnostics
big = dict(PAYLOAD, selection="x" * 9000,
           diagnostics=[{"line": 1, "severity": "warning", "message": "m%d" % i}
                        for i in range(50)])
st, _ = post("/api/context/editor", big)
st2, body2 = get("/api/context/editor?session=" + SID_Q)
_state2 = body2.get("state") or {}
check("A8 selection is capped at the CONFIGURED value with a marker",
      st == 200 and len(_state2.get("selection") or "") <= 280 + 32
      and "[truncated]" in (_state2.get("selection") or ""),
      "len=%s" % len(_state2.get("selection") or ""))
check("A9 diagnostics are capped at the CONFIGURED value",
      len(_state2.get("diagnostics") or []) == 3,
      "n=%s" % len(_state2.get("diagnostics") or []))

# restore the readable payload for B
post("/api/context/editor", PAYLOAD)

# ---- B: the NEXT user turn carries it --------------------------------------
blk = editorctx.block(SID)
check("B1 the block names the editor and the file",
      "Editor context from the client editor" in blk and PAYLOAD["file"] in blk, blk[:120])

ctx = agent.user_turn_context(session_id=SID, sess={"id": SID}, history=[])
check("B2 user_turn_context carries the editor block",
      "Editor context from the client editor" in ctx and "undefined name" in ctx,
      ctx[:160])

ctx2 = agent.user_turn_context(session_id=SID, sess={"id": SID},
                               history=[{"role": "user", "content": blk}])
check("B3 a byte-identical repeat in the previous turn is skipped",
      "Editor context from the client editor" not in ctx2, ctx2[:160])

# ---- C: TTL and clear ------------------------------------------------------
_real_now = editorctx._now
editorctx._now = lambda: _real_now() + editorctx.cfg()["ttl_secs"] + 1
st, body = get("/api/context/editor?session=" + SID_Q)
check("C1 past the CONFIGURED TTL the slot reads absent",
      st == 200 and body.get("present") is False, "status=%s body=%s" % (st, body))
check("C2 an expired slot builds no block", editorctx.block(SID) == "")
editorctx._now = _real_now

post("/api/context/editor", PAYLOAD)
st, body = delete("/api/context/editor?session=" + SID_Q)
check("C3 DELETE clears the slot", st == 200 and body.get("cleared") is True,
      "status=%s body=%s" % (st, body))
st, body = get("/api/context/editor?session=" + SID_Q)
check("C4 after DELETE the slot is absent", body.get("present") is False,
      "status=%s body=%s" % (st, body))

# ---- D: the thin-client chat alias -----------------------------------------
st, body = post("/api/sessions/%s/chat" % SID_Q, {})
check("D1 the alias reaches /api/chat (message required)",
      st == 400 and body.get("error") == "message required",
      "status=%s body=%s" % (st, body))

st_par, body_par = post("/api/chat", {"session": SID})
check("D2 the alias answers exactly like /api/chat for the same body",
      (st, body) == (st_par, body_par),
      "alias=%s/%s direct=%s/%s" % (st, body, st_par, body_par))

st, body = post("/api/sessions/%s/chat" % urllib.parse.quote("../../etc/passwd", safe=""), {})
check("D3 the alias refuses a malformed sid",
      st == 400 and body.get("error") == "bad session id", "status=%s body=%s" % (st, body))

_gone = server.get_or_create_session("sf-editorctx-gone")
_gone_id = _gone["id"]
delete("/api/sessions/" + urllib.parse.quote(_gone_id, safe=""))
st, body = post("/api/sessions/%s/chat" % urllib.parse.quote(_gone_id, safe=""),
                {"message": "hello"})
check("D4 the alias honours the path sid (a deleted session is the handler's 404)",
      st == 404 and body.get("error") == "session was deleted",
      "status=%s body=%s" % (st, body))

_srv.shutdown()
_srv.server_close()

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
