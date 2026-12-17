#!/usr/bin/env python3
"""Cloudflare-style Code Mode facade for Longrun's OWN MCP server.

An external MCP client (Paperclip / OpenClaw / Hermes / Goose / Claude) that
pilots Longrun used to ingest ~20 named ``longrun_*`` tool schemas. This module
adds a code-mode front door so it can instead ingest TWO:

  * ``longrun_search {query, limit?}`` — a compact, ranked index of what the SDK
    and the tool registry offer (name, one-line description, required args,
    return shape). No schema dump; the caller pulls only what it needs.
  * ``longrun_code {code, timeout_secs?}`` — run a short Python script against a
    typed SDK bound to the live harness over ``/api/*`` inside the sandbox and
    return ONLY the script's stdout. The catalog and the intermediate results
    never enter the caller's context — only the final value does.

Source: Cloudflare, "Code Mode: the better way to use MCP" (2025-09-26) and
"Code Mode: give agents an entire API in 1,000 tokens" (2026-02-20); Anthropic,
"Code execution with MCP". The gateway-shape evidence (arXiv:2611.19123) says
code mode is the dominant effect where it lands (70-90% fewer tokens) and that
return-shape hints are first-order — so the SDK stubs carry a ``returns`` hint.

The switch ``LONGRUN_MCP_CODEMODE`` selects the surface:
  * ``on`` (default) — the two facade tools AND the named tools;
  * ``only``         — ONLY the two facade tools (Cloudflare's 2-tool server);
  * ``off``          — the named tools only (the pre-facade behaviour).

The SDK calls the harness HTTP API (``POST /api/tools/call`` for a registered
tool, ``/api/chat`` … for the rest) because a sandboxed child process cannot hold
the server's ``api`` object. One truth: the same ``/api/*`` the WebUI and the
stdio ``HttpApi`` already use. The child needs the harness reachable on the
sandbox's network (``sandbox.network: true``).
"""

import json
import os
import re

MODE_ENV = "LONGRUN_MCP_CODEMODE"
CODE_MODE_TOOLS = ("longrun_search", "longrun_code")
_OFF_VALUES = ("off", "0", "false", "no", "disabled")
_ONLY_VALUES = ("only",)

#: coordinates file written next to the staged script (removed after the run)
COORDS_FILE = "_longrun_mcp.json"


def current_mode():
    """The code-mode surface: ``"on"`` (default) | ``"only"`` | ``"off"``."""
    raw = str(os.environ.get(MODE_ENV) or "").strip().lower()
    if raw in _OFF_VALUES:
        return "off"
    if raw in _ONLY_VALUES:
        return "only"
    return "on"


def keep_tool(name, mode_value):
    """Whether a tool name is offered on ``tools/list`` under this mode."""
    is_code = name in CODE_MODE_TOOLS
    if mode_value == "off":
        return not is_code
    if mode_value == "only":
        return is_code
    return True


# ------------------------------------------------------------------- tools ---

SEARCH_TOOL = {
    "name": "longrun_search",
    "description": (
        "Code mode: search what the Longrun SDK and tool registry offer and get "
        "COMPACT stubs (name, one-line description, required args, return shape) — "
        "no schema dump. Then compose several calls in ONE longrun_code script "
        "instead of many round-trips."),
    "inputSchema": {"type": "object", "properties": {
        "query": {"type": "string", "description":
                  "words from your task (omit for the whole index, SDK ops first)"},
        "limit": {"type": "integer", "description": "max rows (default 20, cap 100)"}},
        "required": []},
}

CODE_TOOL = {
    "name": "longrun_code",
    "description": (
        "Code mode: run a short Python script against the typed Longrun SDK in the "
        "sandbox and return ONLY its stdout. SDK functions: status(), "
        "chat(message, session=None, model=None), plan(goal=None), "
        "tasks(action='list', **kw), turn(goal, max_steps=6, model=None), "
        "feed(since=0, limit=40), tools(), approvals(action='list', **kw), "
        "call(tool, args=None). Compose many calls and print just what you need — "
        "the catalog and intermediate results never enter your context. Use "
        "longrun_search first to learn the names and their arguments."),
    "inputSchema": {"type": "object", "properties": {
        "code": {"type": "string", "description": "the Python script to run"},
        "timeout_secs": {"type": "integer", "description": "optional timeout override"}},
        "required": ["code"]},
}


# The typed SDK the script may call. `returns` is the return-shape hint the
# arXiv:2611.19123 evidence calls first-order for code mode.
SDK_OPS = [
    {"name": "status", "required": [], "returns": "{service, router, models, ...}",
     "description": "Health, model roster and router state of the Longrun harness."},
    {"name": "chat", "required": ["message"], "returns": "{session, reply, reasoning}",
     "description": "Send a message to a Longrun chat and get the reply."},
    {"name": "plan", "required": [], "returns": "the plan object",
     "description": "Read the current PLAN, or generate one from a goal."},
    {"name": "tasks", "required": [], "returns": "{tasks, remaining} | the task",
     "description": "Read or mutate the tasks board (action=list|add|set)."},
    {"name": "turn", "required": ["goal"], "returns": "the agent run trace",
     "description": "Run the sense-think-act agent loop toward a goal."},
    {"name": "feed", "required": [], "returns": "{events: [...]}",
     "description": "Recent harness events (chat, plan/tasks, tools, approvals)."},
    {"name": "tools", "required": [], "returns": "[tool rows]",
     "description": "The tool registry with its policy (names + schemas)."},
    {"name": "approvals", "required": [], "returns": "{approvals: [...]} | the decision",
     "description": "List the approval queue or decide a pending action."},
    {"name": "call", "required": ["tool"], "returns": "the tool result dict",
     "description": "Call ANY registered Longrun tool through the approval gate."},
]


def search(query="", limit=20):
    """A compact, ranked index over the SDK ops + the tool registry (keyword).

    ``returns`` is annotated for the SDK ops (we author them); a registry tool
    reached through ``call()`` reports a generic ``-> dict``. No input schema is
    dumped — only the stub line.
    """
    try:
        limit = max(1, min(int(limit or 20), 100))
    except (TypeError, ValueError):
        limit = 20
    rows = [{"kind": "sdk", "name": op["name"], "description": op["description"],
             "required": list(op["required"]), "returns": op["returns"]}
            for op in SDK_OPS]
    try:
        from longrun.tools import registry
        for t in registry.catalog():
            if not t.get("enabled", True):
                continue
            name = t.get("name") or ""
            rows.append({
                "kind": "mcp" if "__" in name else "tool",
                "name": name,
                "description": (t.get("description") or "").strip(),
                "required": list((t.get("inputSchema") or {}).get("required") or []),
                "returns": "-> dict",
            })
    except Exception:  # noqa: BLE001 — discovery must never fail
        pass
    term = str(query or "").strip().lower()
    if term:
        words = [w for w in re.split(r"\W+", term) if w]

        def _score(row):
            hay = ("%s %s" % (row.get("name", ""), row.get("description", ""))).lower()
            return sum(1 for w in words if w in hay)

        rows = [r for r in rows if _score(r) > 0]
        rows.sort(key=lambda r: (-_score(r), str(r.get("name", ""))))
    else:
        rows.sort(key=lambda r: (0 if r.get("kind") == "sdk" else 1,
                                 str(r.get("name", ""))))
    total = len(rows)
    return {"kind": "code-mode-index", "results": rows[:limit], "total": total}


# ------------------------------------------------------------ exec / sdk -----

# The prelude is prepended to the caller's script. It defines the typed SDK as
# thin functions over the harness HTTP API; it never prints, so only the caller's
# own output reaches stdout. Coordinates come from a transient file in the
# workspace (sandbox.run passes no env, and the host backend scrubs the child
# env), falling back to LONGRUN_URL / LONGRUN_TOKEN.
SDK_PRELUDE = r'''
# --- Longrun Code Mode SDK (auto-generated; do NOT edit) -------------------
import json as _json, os as _os
import urllib.request as _urlreq, urllib.error as _urlerr


def _coords():
    c = {"url": _os.environ.get("LONGRUN_URL", "http://127.0.0.1:8790"),
         "token": _os.environ.get("LONGRUN_TOKEN", "")}
    try:
        with open("_longrun_mcp.json", "r", encoding="utf-8") as _f:
            _d = _json.load(_f)
        if isinstance(_d, dict):
            if _d.get("url"):
                c["url"] = _d["url"]
            if _d.get("token") is not None:
                c["token"] = _d["token"]
    except Exception:
        pass
    return c


def _req(path, body=None, method=None):
    c = _coords()
    url = c["url"].rstrip("/") + path
    data = _json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if c["token"]:
        headers["Authorization"] = "Bearer " + c["token"]
    verb = method or ("POST" if data is not None else "GET")
    req = _urlreq.Request(url, data=data, method=verb, headers=headers)
    try:
        with _urlreq.urlopen(req, timeout=120) as r:
            raw = r.read().decode("utf-8") or "{}"
    except _urlerr.HTTPError as e:
        try:
            raw = e.read().decode("utf-8")
        except Exception:
            raw = ""
        raise RuntimeError("longrun %s -> HTTP %d: %s" % (path, e.code, raw[:400]))
    except Exception as e:
        raise RuntimeError("longrun %s: cannot reach %s (%s)" % (path, c["url"], e))
    try:
        return _json.loads(raw)
    except ValueError:
        return raw


def status():
    """-> {service, router, models, ...}"""
    return _req("/api/status")


def chat(message, session=None, model=None):
    """-> {session, reply, reasoning}"""
    return _req("/api/chat", {"message": message, "session": session, "model": model})


def plan(goal=None):
    """-> the current plan, or a freshly generated one"""
    if goal:
        return _req("/api/plan/generate", {"goal": goal})
    return _req("/api/plan")


def tasks(action="list", **kw):
    """-> {tasks, remaining} | the mutated task"""
    if action == "add":
        return _req("/api/tasks", {"title": kw.get("title", "")}, method="POST")
    if action == "set":
        return _req("/api/tasks", {"id": kw.get("id"), "status": kw.get("status")},
                    method="PATCH")
    return _req("/api/tasks")


def turn(goal, max_steps=6, model=None):
    """-> the agent run trace"""
    return _req("/api/agent/run", {"goal": goal, "max_steps": max_steps, "model": model})


def feed(since=0, limit=40):
    """-> {events: [...]}"""
    return _req("/api/feed/recent?since=%d&limit=%d" % (int(since), int(limit)))


def tools():
    """-> the tool registry rows"""
    return _req("/api/tools")


def approvals(action="list", **kw):
    """-> the queue, or one decision"""
    if action == "decide":
        return _req("/api/approvals/" + str(kw.get("id")),
                    {"decision": kw.get("decision"), "by": kw.get("by", "code-mode")})
    return _req("/api/approvals")


def call(tool, args=None, run_id=None):
    """-> the registered tool's result (through the approval gate)"""
    return _req("/api/tools/call", {"tool": tool, "args": args or {}, "run_id": run_id})
# --- end Longrun Code Mode SDK ---------------------------------------------
'''


def run_code(code, base=None, token=None, timeout_secs=None):
    """Stage the SDK prelude + the caller's script in the sandbox and run it.

    Returns the child's exit code, backend and stdout/stderr; ONLY stdout is the
    payload the facade forwards. The staged script and the coordinates file are
    removed afterwards. The script is refused by the same Nucleous write gate as
    ``python.run``.
    """
    code = str(code or "")
    if not code.strip():
        return {"ok": False, "error": "code required"}
    try:
        from longrun.tools import sandbox
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "sandbox unavailable: %s" % e}
    run_id = "mcp-code"
    try:
        ws = sandbox.workspace_for(run_id)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "no sandbox workspace: %s" % e}
    try:
        from longrun.tools import matrix_guard
        ok_py, err_py = matrix_guard.check_python_write(code, workspace=ws)
        if not ok_py:
            return {"ok": False, "exit_code": 126, "error": err_py,
                    "backend": "host", "sandboxed": False}
    except Exception:  # noqa: BLE001 — a broken guard must not block the run
        pass
    coords = {
        "url": base or os.environ.get("LONGRUN_URL", "http://127.0.0.1:8790"),
        "token": token if token is not None else os.environ.get("LONGRUN_TOKEN", ""),
    }
    script = "_repl_%s.py" % os.urandom(4).hex()
    cpath = os.path.join(ws, COORDS_FILE)
    spath = os.path.join(ws, script)
    try:
        with open(cpath, "w", encoding="utf-8") as f:
            json.dump(coords, f)
        try:
            os.chmod(cpath, 0o600)
        except OSError:
            pass
        with open(spath, "w", encoding="utf-8") as f:
            f.write(SDK_PRELUDE)
            f.write("\n")
            f.write(code)
            f.write("\n")
        try:
            # Selective sandbox (2026-12-17): codemode composes and runs
            # code and stages a token coords file — an untrusted surface,
            # so it runs trust-locked (isolated backend or refusal, never
            # the host). Filesystem isolation only: --network host stays,
            # so the SDK callback to the harness API keeps working.
            res = sandbox.run("python3 " + script, run_id=run_id,
                              timeout=timeout_secs, workspace=ws,
                              trust="locked")
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "sandbox run failed: %s" % e}
    finally:
        for path in (spath, cpath):
            try:
                os.remove(path)
            except OSError:
                pass
    exit_code = res.get("exit_code")
    ok = exit_code == 0
    return {
        "ok": ok,
        "stdout": res.get("stdout", "") or "",
        "stderr": res.get("stderr", "") or "",
        "exit_code": exit_code,
        "backend": res.get("backend"),
        "sandboxed": res.get("sandboxed"),
        "error": "" if ok else (res.get("error")
                                or (res.get("stderr") or "").strip()
                                or "exit code %s" % exit_code),
    }
