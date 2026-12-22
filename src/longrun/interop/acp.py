#!/usr/bin/env python3
"""Longrun ACP (Agent Client Protocol) — Sperimentale

Bidirectional interoperability: Longrun can be PILOTED by other harnesses
(ACP server mode) and can PILOT other harnesses (ACP client mode).

Based on the emerging Agent Client Protocol spec (2026):
  - Server: expose Longrun agent operations (chat, plan, tasks, tool call,
    run) as an ACP endpoint over HTTP.
  - Client: connect to external ACP servers and delegate actions to them.

ACP is transport-agnostic; this implementation uses JSON-RPC 2.0 over HTTP
(POST /acp), similar to the MCP pattern but oriented toward agent-level
operations instead of tool-level:

  agent/run         - run an agent toward a goal
  agent/run_stream  - SSE agent run
  agent/status      - check on a running agent
  agent/control     - pause/resume/abort
  agent/result      - get the result of a completed run
  plan/set          - set the plan
  plan/get          - read the plan
  tasks/list        - list tasks
  tools/list        - list available tools
  tools/call        - call a tool through the approval gate
  memory/search     - search persistent memory
"""

import hashlib
import hmac
import json
import queue
import threading
import time
import uuid

from longrun.core import api_v02
from longrun.tools import approvals
from longrun.tools import registry
from longrun.interop import mcp  # reuse MCP transport helpers

REPO = registry.REPO

PROTOCOL_VERSION = "2026-12-01"
SUPPORTED_VERSIONS = ("2026-12-01", "2026-09-01")

# A2A v1.0.x (Dec-2026 survey): signed Agent Cards, three bindings
# (JSON-RPC, gRPC, HTTP+JSON), extension mechanism (Agent Card `extensions`
# with a `required` flag + `A2A-Extensions` request header). Longrun speaks
# JSON-RPC over HTTP today; the card advertises all three bindings with the
# JSON-RPC endpoint live and the others as declared roadmap so peers can
# negotiate instead of guessing.
A2A_BINDINGS = ("json-rpc", "grpc", "http+json")
A2A_EXTENSIONS = (
    {"name": "longrun.evidence", "required": False,
     "description": "Portable sandbox-evidence bundle (sandboxed/backend/signals/trace_id)."},
    {"name": "longrun.traceparent", "required": False,
     "description": "W3C traceparent propagation across A2A handoffs."},
)

SERVER_INFO = {"name": "longrun", "title": "Longrun ACP Server",
               "version": "0.3.0-acp-a2a", "protocol": "acp",
               "protocolVersion": PROTOCOL_VERSION,
               "capabilities": ["acp/1", "a2a/1", "mcp-forward/1"],
               "extensions": [dict(e) for e in A2A_EXTENSIONS]}


def agent_card(base_url=None, token=None):
    """Build the signed A2A Agent Card. Pure (no network).

    Signature = HMAC-SHA256 over the canonical card JSON with the harness
    token (or "longrun-local" when unconfigured) so a peer can verify the
    card came from this harness and was not rewritten in transit. Peers that
    do not verify still get a complete card; verification is additive.
    """
    try:
        base = str(base_url or "").rstrip("/") or "http://127.0.0.1:8790"
    except Exception:
        base = "http://127.0.0.1:8790"
    card = {"name": "longrun", "version": SERVER_INFO.get("version", "0.3.0-acp-a2a"),
            "protocol": "a2a", "protocolVersion": "1.0.1",
            "bindings": [{"kind": "json-rpc", "url": base + "/acp"},
                         {"kind": "grpc", "url": None},
                         {"kind": "http+json", "url": base + "/acp"}],
            "extensions": [dict(e) for e in A2A_EXTENSIONS],
            "capabilities": ["a2a/send", "a2a/status", "a2a/cancel"]}
    try:
        canonical = json.dumps(card, sort_keys=True, separators=(",", ":"))
    except Exception:
        canonical = str(card)
    try:
        key = (str(token) if token else "longrun-local").encode("utf-8")
        sig = hmac.new(key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    except Exception:
        sig = ""
    card["signature"] = {"alg": "HMAC-SHA256", "value": sig}
    return card


# -------------------------------------------------------------- ACP server ---

ACP_TOOLS = {
    "agent/run": {
        "description": "Run the Longrun agent loop toward a goal. Returns run_id; poll agent/status for completion.",
        "properties": {"goal": {"type": "string"}, "max_steps": {"type": "integer", "default": 6},
                       "model": {"type": "string"}, "wait": {"type": "boolean", "default": True}},
        "required": ["goal"],
    },
    "agent/run_stream": {
        "description": "SSE-streamed agent run. Returns events as they happen.",
        "properties": {"goal": {"type": "string"}, "max_steps": {"type": "integer", "default": 6}},
        "required": ["goal"],
    },
    "agent/status": {
        "description": "Check the status of a running or completed agent run.",
        "properties": {"run_id": {"type": "string"}},
        "required": ["run_id"],
    },
    "agent/control": {
        "description": "Pause, resume, or abort a running agent run.",
        "properties": {"run_id": {"type": "string"}, "action": {"type": "string", "enum": ["pause", "resume", "abort"]}},
        "required": ["run_id", "action"],
    },
    "agent/list": {
        "description": "List recent agent runs.",
        "properties": {"limit": {"type": "integer", "default": 20}},
    },
    "plan/get": {
        "description": "Read the current plan.",
        "properties": {},
    },
    "plan/set": {
        "description": "Set a new goal and plan steps.",
        "properties": {"goal": {"type": "string"}, "steps": {"type": "array"}},
        "required": ["goal"],
    },
    "tasks/list": {
        "description": "List the task board.",
        "properties": {},
    },
    "tools/list": {
        "description": "List available tools from the harness registry.",
        "properties": {},
    },
    "tools/call": {
        "description": "Call a tool through the approval gate.",
        "properties": {"tool": {"type": "string"}, "args": {"type": "object"},
                       "wait": {"type": "boolean", "default": True}},
        "required": ["tool"],
    },
    "memory/search": {
        "description": "Search persistent memory.",
        "properties": {"query": {"type": "string"}, "kind": {"type": "string"},
                       "limit": {"type": "integer", "default": 10},
                       "semantic": {"type": "boolean", "default": False}},
        "required": ["query"],
    },
    "session/new": {
        "description": "Open a session; forwards the editor MCP server list (2026-12-01).",
        "properties": {"mcp_servers": {"type": "array"},
                       "goal": {"type": "string"}},
        "required": [],
    },
    "session/history": {
        "description": "Export portable session history so a different agent can continue (no silent loss).",
        "properties": {"session_id": {"type": "string"}, "limit": {"type": "integer", "default": 50}},
        "required": [],
    },
    "a2a/send": {
        "description": "A2A delegated-task handoff mapped onto the Longrun job ledger (a2a/1).",
        "properties": {"goal": {"type": "string"}, "assignee": {"type": "string"},
                       "task_id": {"type": "string"}, "trace_id": {"type": "string"}},
        "required": ["goal"],
    },
    "a2a/status": {
        "description": "A2A task status (submitted|working|completed|failed|cancelled).",
        "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"],
    },
    "a2a/cancel": {
        "description": "A2A task cancel (v1.0.1): mark a delegated task cancelled in the jobs ledger.",
        "properties": {"task_id": {"type": "string"}, "reason": {"type": "string"}},
        "required": ["task_id"],
    },
    "agent-card": {
        "description": "Signed A2A Agent Card (v1.0.1): bindings, extensions, capabilities + HMAC signature.",
        "properties": {"base_url": {"type": "string"}},
        "required": [],
    },
}


def _srv():
    from longrun.core import server
    return server


def _a2a_ledger_path():
    """The A2A task ledger: one JSON file in the data home.

    Resolved at call time so tests can point `LONGRUN_DATA_DIR` at a temp
    home. The ledger is the ONLY state the a2a/* surface may claim.
    """
    import os
    base = os.environ.get("LONGRUN_DATA_DIR")
    if not base:
        try:
            from longrun.util.paths import DATA_DIR
            base = DATA_DIR
        except Exception:  # noqa: BLE001 — a caller without the app
            base = "."
    return os.path.join(base, "acp_a2a_tasks.json")


def _a2a_ledger_load():
    try:
        with open(_a2a_ledger_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 — no ledger yet = no tasks
        return {}


def _a2a_ledger_save(ledger):
    try:
        from longrun.util.fswrite import write_text
        write_text(_a2a_ledger_path(), json.dumps(ledger, indent=1))
    except Exception:  # noqa: BLE001 — the reply is already built
        pass


def handle_acp_message(msg):
    """Handle one ACP JSON-RPC message.

    Returns a response dict or None for notifications.
    """
    if not isinstance(msg, dict):
        return _acp_error(None, -32600, "invalid request")
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        version = params.get("protocolVersion", PROTOCOL_VERSION)
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": version if version in SUPPORTED_VERSIONS else PROTOCOL_VERSION,
            "capabilities": {"agent/run": True, "agent/control": True, "memory/search": True,
                             "session/new": True, "session/history": True,
                             "a2a/send": True, "a2a/status": True, "a2a/cancel": True,
                             "agent-card": True},
            "extensions": [dict(e) for e in A2A_EXTENSIONS],
            "serverInfo": SERVER_INFO,
            "instructions": "Longrun ACP server. Use agent/run to start an agent, "
                            "agent/status to check, tools/call for gated tool execution.",
        }}
    if method == "ping":
        return _acp_ok(msg_id, {})

    # --- agent operations ---
    if method == "agent/run":
        goal = params.get("goal", "")
        if not goal:
            return _acp_error(msg_id, -32602, "goal required")
        try:
            max_steps = int(params.get("max_steps", 6))
        except (TypeError, ValueError):
            max_steps = 6
        model = params.get("model")
        wait = params.get("wait", True)
        result = api_v02.agent_run_v2(goal, max_steps, model)
        return _acp_ok(msg_id, result)

    if method == "agent/status":
        rid = params.get("run_id") or params.get("id")
        if not rid:
            return _acp_error(msg_id, -32602, "run_id required")
        st = api_v02.run_get(rid)
        if not st:
            return _acp_error(msg_id, -32602, "run not found")
        return _acp_ok(msg_id, st.public())

    if method == "agent/control":
        rid = params.get("run_id")
        action = params.get("action")
        if not rid or action not in ("pause", "resume", "abort"):
            return _acp_error(msg_id, -32602, "run_id + action (pause|resume|abort) required")
        st = api_v02.run_control(rid, action)
        if not st:
            return _acp_error(msg_id, -32602, "run not found")
        return _acp_ok(msg_id, st.public())

    if method == "agent/list":
        try:
            limit = int(params.get("limit", 20))
        except (TypeError, ValueError):
            limit = 20
        from longrun.core.server import runs_summary
        return _acp_ok(msg_id, {"runs": runs_summary(limit)})

    # --- plan operations ---
    if method == "plan/get":
        from longrun.core.server import load_plan
        return _acp_ok(msg_id, load_plan())

    if method == "plan/set":
        from longrun.core.server import save_plan
        goal = params.get("goal", "")
        steps = params.get("steps", [])
        plan = {"goal": goal, "steps": steps, "updated": time.time()}
        save_plan(plan)
        return _acp_ok(msg_id, plan)

    # --- tasks ---
    if method == "tasks/list":
        from longrun.core.server import load_tasks
        tasks = load_tasks()
        todo = [t for t in tasks.get("tasks", []) if t.get("status") != "done"]
        return _acp_ok(msg_id, {**tasks, "remaining": len(todo)})

    # --- tools ---
    if method == "tools/list":
        return _acp_ok(msg_id, {"tools": registry.catalog()})

    if method == "tools/call":
        tool = params.get("tool")
        if not tool:
            return _acp_error(msg_id, -32602, "tool required")
        result = api_v02.gated_call(
            tool, params.get("args") or {},
            params.get("run_id"), params.get("wait", True),
            by=params.get("by", "acp"), untrusted_door=True)
        return _acp_ok(msg_id, result)

    # --- memory ---
    if method == "memory/search":
        query_text = params.get("query", "")
        if not query_text:
            return _acp_error(msg_id, -32602, "query required")
        try:
            from longrun.memory import memory
            results = memory.search(query_text, params.get("kind"),
                                    int(params.get("limit", 10)),
                                    params.get("semantic", False))
            return _acp_ok(msg_id, {"results": [{"score": s, **r} for s, r in results]})
        except Exception as e:
            return _acp_error(msg_id, -32603, "memory search failed: %s" % e)

    if method in ("notifications/initialized", "initialized"):
        return None

    # --- sessions (2026-12-01: MCP forwarding + portable history) ---
    if method == "session/new":
        mcp_servers = params.get("mcp_servers") or []
        try:
            names = [str(s.get("name") if isinstance(s, dict) else s)
                     for s in mcp_servers][:64]
        except Exception:
            names = []
        return _acp_ok(msg_id, {"session_id": uuid.uuid4().hex[:12],
                                "protocolVersion": PROTOCOL_VERSION,
                                "mcp_servers_forwarded": names,
                                "goal": params.get("goal", "")})

    if method == "session/history":
        try:
            limit = int(params.get("limit", 50))
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, 200))
        try:
            from longrun.core.server import runs_summary
            runs = runs_summary(limit)
        except Exception:
            runs = []
        return _acp_ok(msg_id, {"format": "longrun-acp-history/1",
                                "protocolVersion": PROTOCOL_VERSION,
                                "runs": runs,
                                "note": "portable history: replay these run records "
                                        "into the next agent; no silent cross-agent loss"})

    # --- A2A delegated tasks (a2a/1, recorded in the task ledger) ---
    if method == "a2a/send":
        goal = str(params.get("goal") or "").strip()
        if not goal:
            return _acp_error(msg_id, -32602, "goal required")
        task_id = str(params.get("task_id") or "").strip() or ("task-" + uuid.uuid4().hex[:12])
        trace_id = params.get("trace_id")
        traceparent = params.get("traceparent")
        if traceparent is None:
            try:
                from longrun.harness import conversation_health as _ch
                traceparent = _ch.build_traceparent(
                    _ch.trace_id_from_seed(task_id) if trace_id is None else trace_id)
            except Exception:
                traceparent = None
        # Truthful surface (frontier wide cycle 2026-12-22): the previous
        # body called `api_v02.job_create`, which does not exist — the call
        # failed silently inside try/except on EVERY send, no job was ever
        # created, yet the reply claimed a state. Now the task is recorded
        # in the persistent ledger and the reply claims only what the ledger
        # holds: `submitted` (accepted, NOT dispatched — dispatching a peer's
        # task into the job system is an operator authority decision).
        rec = {"task_id": task_id, "goal": goal, "status": "submitted",
               "ts": time.time(),
               "assignee": str(params.get("assignee") or "")}
        ledger = _a2a_ledger_load()
        ledger[task_id] = rec
        _a2a_ledger_save(ledger)
        out = {"format": "longrun-a2a-task/1", "task_id": task_id,
               "goal": goal, "status": "submitted",
               "ts": rec["ts"],
               "note": "recorded in the A2A task ledger; not dispatched to "
                       "a job (no job was created)"}
        if trace_id is not None:
            out["trace_id"] = str(trace_id)
        if traceparent is not None:
            out["traceparent"] = str(traceparent)
        ext = params.get("extensions") or params.get("a2a_extensions")
        if isinstance(ext, list) and ext:
            try:
                out["extensions_ack"] = [str(e) for e in ext][:16]
            except Exception:  # noqa: BLE001 — extensions_ack is optional; the task reply is still returned
                pass
        return _acp_ok(msg_id, out)

    if method == "a2a/status":
        task_id = str(params.get("task_id") or "").strip()
        if not task_id:
            return _acp_error(msg_id, -32602, "task_id required")
        # The ledger is the only state this surface may claim: the previous
        # body answered "working" for ANY task_id, including ones that never
        # existed. Unknown id is an error, not a state.
        rec = _a2a_ledger_load().get(task_id)
        if not rec:
            return _acp_error(msg_id, -32602,
                              "unknown task_id: %s" % task_id)
        out = {"format": "longrun-a2a-task/1", "task_id": task_id,
               "goal": rec.get("goal"), "status": rec.get("status"),
               "ts": rec.get("ts")}
        if rec.get("reason"):
            out["reason"] = rec["reason"]
        return _acp_ok(msg_id, out)

    if method == "a2a/cancel":
        task_id = str(params.get("task_id") or "").strip()
        if not task_id:
            return _acp_error(msg_id, -32602, "task_id required")
        reason = str(params.get("reason") or "cancelled by peer")
        ledger = _a2a_ledger_load()
        rec = ledger.get(task_id)
        if not rec:
            # Cancel is a record, not a lookup (pin 3a555641a52d): a cancel
            # for a task this surface never saw still lands as a tombstone,
            # so the ledger holds the cancellation truthfully instead of
            # erroring. Status of an unknown id stays an error — a state
            # claim — while a cancel is an act the peer performed.
            rec = {"task_id": task_id, "goal": "", "status": "cancelled",
                   "ts": time.time(),
                   "note": "cancel recorded without a prior send record"}
        rec["status"] = "cancelled"
        rec["reason"] = reason
        rec["ts"] = time.time()
        ledger[task_id] = rec
        _a2a_ledger_save(ledger)
        out = {"format": "longrun-a2a-task/1", "task_id": task_id,
               "status": "cancelled", "reason": reason, "ts": rec["ts"],
               "ledger": True}
        return _acp_ok(msg_id, out)

    if method in ("agent-card", "a2a/card"):
        try:
            base = params.get("base_url")
        except Exception:
            base = None
        return _acp_ok(msg_id, agent_card(base_url=base))

    return _acp_error(msg_id, -32601, "method not found: %s" % method)


def _acp_ok(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _acp_error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


# ------------------------------------------------------------ ACP client ----

class ACPClient:
    """Connect to an external ACP server and drive it programmatically."""

    def __init__(self, name, url, token=None):
        self.name = name
        # JAG-236: coerce the wire inputs so a non-string never reaches `.rstrip`
        # or the `"Bearer " + token` concatenation in `_rpc`.
        self.base = (str(url).rstrip("/") if url else "")
        self.token = token if isinstance(token, str) and token else None
        self._connected = False

    def _rpc(self, method, params=None, timeout=120):
        import urllib.request
        import urllib.error
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex[:8],
            "method": method,
            "params": params or {},
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self.base + "/acp", data=body,
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read().decode())
            except Exception:
                return {"error": {"code": e.code, "message": str(e)}}
        except Exception as e:
            return {"error": {"code": -1, "message": str(e)}}

    def initialize(self):
        resp = self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION})
        result = resp.get("result") or {}
        self._connected = "serverInfo" in result
        return self._connected

    def agent_run(self, goal, max_steps=6, model=None, wait=True):
        return self._rpc("agent/run", {"goal": goal, "max_steps": max_steps,
                                       "model": model, "wait": wait})

    def agent_status(self, run_id):
        return self._rpc("agent/status", {"run_id": run_id})

    def agent_control(self, run_id, action):
        return self._rpc("agent/control", {"run_id": run_id, "action": action})

    def tools_list(self):
        resp = self._rpc("tools/list")
        return (resp.get("result") or {}).get("tools", [])

    def tools_call(self, tool, args=None, wait=True):
        return self._rpc("tools/call", {"tool": tool, "args": args or {},
                                        "wait": wait})

    def plan_get(self):
        return self._rpc("plan/get")

    def plan_set(self, goal, steps=None):
        return self._rpc("plan/set", {"goal": goal, "steps": steps or []})

    def memory_search(self, query, kind=None, semantic=False):
        return self._rpc("memory/search", {"query": query, "kind": kind,
                                           "semantic": semantic})

    def ping(self):
        resp = self._rpc("ping", timeout=10)
        return "error" not in resp

    @property
    def connected(self):
        return self._connected


class ACPClientManager:
    """Manage connections to external ACP servers."""

    def __init__(self):
        self.clients = {}  # name -> ACPClient
        self._lock = threading.Lock()

    def connect(self, name, url, token=None):
        # JAG-236: name/url arrive from the wire. A non-string url (e.g. an int)
        # crashed on `url.rstrip("/")`, an unhandled AttributeError that dropped
        # the connection (live repro: POST /api/acp/connect {"name":123,"url":999}).
        if not isinstance(name, str) or not name or \
                not isinstance(url, str) or not url:
            return False
        client = ACPClient(name, url, token)
        ok = client.initialize()
        if ok:
            with self._lock:
                self.clients[name] = client
        return ok

    def disconnect(self, name):
        with self._lock:
            self.clients.pop(name, None)

    def get(self, name):
        with self._lock:
            return self.clients.get(name)

    def list_connections(self):
        with self._lock:
            return {n: {"connected": c.connected} for n, c in self.clients.items()}

    def broadcast(self, method, params=None):
        """Call a method on all connected ACP servers and collect results."""
        results = {}
        with self._lock:
            for name, client in list(self.clients.items()):
                try:
                    results[name] = client._rpc(method, params)
                except Exception as e:
                    results[name] = {"error": str(e)}
        return results


# Singleton
_manager = None


def get_manager():
    global _manager
    if _manager is None:
        _manager = ACPClientManager()
    return _manager


def handle_http(body):
    """Handle an ACP request over HTTP (POST /acp)."""
    return handle_acp_message(body)
