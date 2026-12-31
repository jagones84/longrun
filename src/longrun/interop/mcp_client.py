#!/usr/bin/env python3
"""Longrun MCP client — v0.3 / Sperimentale

Connects to external MCP servers (Filesystem, Playwright, GitHub, etc.) and
exposes their tools as native Longrun tools through the registry.

Two transports:
- **stdio**: spawn a subprocess, speak JSON-RPC over its stdin/stdout
- **HTTP** / **SSE**: POST /mcp (streamable-HTTP) or connect to an SSE endpoint

Configuration: `config/mcp_clients.yaml` (or JSON). Examples:

    clients:
      filesystem:
        command: "npx"
        args: ["-y", "@modelcontextprotocol/server-filesystem", "/home/YOU"]
        enabled: true
      playwright:
        command: "npx"
        args: ["-y", "@playwright/mcp"]
        enabled: true
      github:
        url: "http://127.0.0.1:8791/mcp"
        enabled: true
      brave-search:
        command: "npx"
        args: ["-y", "@anthropic/mcp-brave-search"]
        enabled: false

Usage:
    from longrun.interop.mcp_client import MCPClientManager
    manager = MCPClientManager()
    manager.start_all()         # spawn configured clients
    tools = manager.list_tools()  # merge all client tools
    manager.call_tool("filesystem__read", {"path": "/etc/hostname"})
"""

import collections
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

from longrun.util import osutil
from longrun.util import paths
from longrun.util.dataio import read_yaml, dump_yaml
from longrun.util.fswrite import write_json  # 3e2ec5d94cc6: atomic local MCP config
from longrun.util.fswrite import write_text
from longrun.tools import registry

REPO = registry.REPO
CONFIG_PATH = os.path.join(REPO, "config", "mcp_clients.yaml")
CONFIG_JSON_PATH = os.path.join(REPO, "config", "mcp_clients.json")
# JAG-108: user-added clients live in a LOCAL, gitignored file so tokens/paths
# never reach the tracked repo (workspace rule: no secrets in the repository).
CONFIG_LOCAL_PATH = paths.config_overlay_path(os.path.join(REPO, "config"),
                                             "mcp_clients.local.yaml")
CONFIG_LOCAL_JSON_PATH = os.path.join(REPO, "config", "mcp_clients.local.json")

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# Keys a user may set from the API/UI (never arbitrary passthrough).
ALLOWED_CLIENT_KEYS = ("enabled", "command", "args", "url", "headers", "env", "cwd")

PROTOCOL_VERSION = "2025-06-18"
# The 2026-07-28 stateless revision is an ADDITION: we still initialize with
# 2025-06-18 (a 2025-only server is unaffected) but accept a server that answers
# 2026-07-28, after which each request carries `params._meta` (see `_send_raw`).
LATEST_PROTOCOL = "2026-07-28"
SUPPORTED_PROTOCOLS = ("2026-07-28", "2025-06-18", "2025-03-26", "2024-11-05")

# A credential reference (`${VAR}` / `$VAR`) that `os.path.expandvars` could not
# resolve. Measured 2026-11-15: the GitHub connector ships
# `Authorization: Bearer ${GITHUB_PERSONAL_ACCESS_TOKEN}`, this install only had
# `GITHUB_TOKEN`, so the literal placeholder went out and GitHub answered
# `400 bad request: Authorization header is badly formatted` — the panel showed a
# bare HTTP status instead of "set this key".
_ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")


_log_lock = threading.Lock()


def log(fmt, *a):
    with _log_lock:
        try:
            msg = fmt % a if a else fmt
        except TypeError:
            msg = " ".join(str(x) for x in (fmt,) + a)
        print("[mcp-client]", msg, file=sys.stderr, flush=True)


def _expand(value):
    """Expand `${VAR}`; return `(text, missing)` where `missing` names unresolved vars.

    `os.path.expandvars` leaves an unknown reference VERBATIM, so a missing key
    silently becomes a literal credential in the request. One helper for both
    transports keeps the diagnosis identical: HTTP headers and stdio env/args.
    """
    out = os.path.expandvars(str(value))
    missing = [(m.group(1) or m.group(2)) for m in _ENV_REF_RE.finditer(out)]
    return out, missing


def _missing_credentials(missing):
    """The operator-facing sentence for one or more unresolved credential refs."""
    names = ", ".join(sorted({str(m) for m in missing if m}))
    return ("missing credential: %s — set it in Settings › Keys, then test again"
            % names)


def _mcp_session_expired(resp):
    """True when a streamable-HTTP MCP response reports a dead session (JAG-74)."""
    if not isinstance(resp, dict):
        return False
    err = resp.get("error")
    if not isinstance(err, dict):
        return False
    msg = str(err.get("message", "")).lower()
    return err.get("code") == -32001 or (
        "session" in msg and any(w in msg for w in ("not found", "expired", "invalid", "terminated")))


def _http_transport_error(resp) -> bool:
    """True for HTTP status and network errors, not MCP JSON-RPC errors."""
    if not isinstance(resp, dict):
        return False
    status = resp.get("_http_status")
    if isinstance(status, int) and 400 <= status < 600:
        return True
    error = resp.get("error")
    if not isinstance(error, dict):
        return False
    return error.get("code") == -1


# Measured 2026-12-14 (service journal): an otherwise healthy GitHub client died on
# startup with `tools/list failed: HTTP status 404 (HTTP transport failure (404))`
# on an endpoint that had answered 46 tools 40 s earlier and answered 46 tools again
# after a manual `mcp.reload`. ONE transient transport error marked the session
# disconnected and `start_all` kept it in the error state ("MCP server 'github' is
# enabled but not connected") until a human intervened.
#
# The replay is BOUNDED and READ-ONLY by construction: `tools/list` is idempotent,
# while replaying `tools/call` could double-apply a write (github__merge_pull_request),
# so only `fetch_tools` retries — never `call_tool`.
TOOLS_LIST_RETRIES = 2          # 1 attempt + 2 replays
TOOLS_LIST_BACKOFF = (0.5, 1.0)  # seconds before replay 1 and replay 2
# A status that MEANS "try again" (a proxy blip, a rate limit, a gateway hiccup).
# 400/401/403/405 are deterministic: the same request fails the same way, so the
# replay would only delay the honest error by 1.5 s.
_TRANSIENT_STATUSES = frozenset((404, 408, 425, 429))


def _tools_list_retryable(resp) -> bool:
    """True when a `tools/list` answer is a TRANSIENT transport failure.

    A JSON-RPC error (bad method, bad params) is NOT retryable: replaying it
    returns the same answer. Only the transport-level class is, and only for a
    status that can clear by itself.
    """
    if not _http_transport_error(resp):
        return False
    status = resp.get("_http_status")
    if isinstance(status, int):
        return status in _TRANSIENT_STATUSES or 500 <= status < 600
    return True  # connection-level failure (code -1): no status at all


def _transport_status(resp) -> str:
    """Short label for a transport failure, for the retry log line."""
    if not isinstance(resp, dict):
        return "no response"
    status = resp.get("_http_status")
    if isinstance(status, int):
        return "HTTP %d" % status
    error = resp.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or "transport failure")[:80]
    return "transport failure"


# --------------------------------------------------------------- session ---

def _hdr_value(value):
    """A header-safe token: a tool name may not carry CR/LF or non-ASCII.

    A raw name would raise in the HTTP layer (or worse, split the header), and
    the header is optional routing metadata, so strip what cannot travel.
    """
    s = str(value if value is not None else "")
    return s.replace("\r", "").replace("\n", "").encode("ascii", "ignore").decode("ascii")


class MCPSession:
    """A single MCP client session (stdio or HTTP)."""

    def __init__(self, name, config):
        self.name = name
        self.config = config
        self.proc = None          # subprocess for stdio
        self.tools = {}           # name -> {name, description, inputSchema}
        self._lock = threading.RLock()
        self._req_id = 0
        self._pending = {}        # id -> queue.Queue
        self._reader = None
        self._stop = False
        self._connected = False
        self._connect_time = None
        self.connection_error = None
        self.tool_error = None
        self._http_base = None    # HTTP transport base URL
        self._http_headers = {}   # extra HTTP headers (e.g. Authorization)
        self._http_session_id = None  # MCP streamable-HTTP session id
        self._server_protocol = None  # version the server negotiated at initialize
        # 2026-11-16: the child's stderr used to be DEVNULL, so a server that
        # refused to start (wrong Node, missing binary, bad flag) answered
        # "initialize returned no response" and the reason was unreachable. The
        # last lines are kept and quoted in `connection_error`.
        self._stderr = collections.deque(maxlen=40)
        self._stderr_thread = None

    @property
    def connected(self):
        return self._connected

    # ---- stdio transport ----

    def _connect_stdio(self, command, args, env):
        full_env = dict(os.environ)
        # `${VAR}` is the documented reference form for a credential, and the HTTP
        # transport already expands it in headers (see _http_headers). Expand it here
        # too, so an MCP preset or connector can carry `KEY=${KEY}` instead of a value.
        # An unresolved reference never reaches the child: it would start with a
        # literal `${KEY}` and fail somewhere far from the cause.
        missing = []
        expanded_env = {}
        for key, value in (env or {}).items():
            text, gone = _expand(value)
            missing.extend(gone)
            expanded_env[key] = text
        full_env.update(expanded_env)
        new_args = []
        for arg in (args or []):
            text, gone = _expand(arg)
            missing.extend(gone)
            new_args.append(text)
        args = new_args
        if missing:
            self.connection_error = _missing_credentials(missing)
            log("%s: %s", self.name, self.connection_error)
            return False
        # A systemd user service does not carry `~/.local/bin`, where a per-user
        # Node install lives: without this the `which` below fails, `or command`
        # keeps the bare name and Popen dies with ENOENT on an installed npx.
        full_env["PATH"] = osutil.launcher_path(full_env)
        resolved_command = shutil.which(command, path=full_env.get("PATH")) or command
        self.proc = subprocess.Popen(
            [osutil.resolve_script(resolved_command)] + args, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=full_env,
            cwd=self.config.get("cwd", REPO), **osutil.popen_kwargs())
        log("%s: spawned pid=%d", self.name, self.proc.pid)

        self._reader = threading.Thread(target=self._read_stdio, daemon=True)
        self._reader.start()
        if getattr(self.proc, "stderr", None) is not None:
            self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
            self._stderr_thread.start()
        return True

    def _read_stderr(self) -> None:
        """Keep the child's last stderr lines (see `_stderr_hint`). Never raises."""
        stream = getattr(self.proc, "stderr", None)
        if stream is None:
            return
        try:
            for line in stream:
                line = (line or "").strip()
                if line:
                    self._stderr.append(line)
        except Exception:  # noqa: BLE001 — a drained pipe is not an error
            pass

    def _stderr_hint(self) -> str:
        """The last thing the server said before it stopped answering."""
        for line in reversed(list(self._stderr)):
            return "server stderr: %s" % line[:200]
        return ""

    def _read_stdio(self) -> None:
        """Route stdio responses and release pending requests when the child exits."""
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    self.connection_error = "stdio server emitted invalid JSON"
                    break
                if not isinstance(msg, dict):
                    self.connection_error = "stdio server emitted non-object JSON-RPC data"
                    break
                mid = msg.get("id")
                if mid is not None:
                    with self._lock:
                        response_queue = self._pending.get(mid)
                    if response_queue is not None:
                        response_queue.put(msg)
                elif msg.get("method") and msg.get("params"):
                    pass  # server-initiated notification — ignore for now
        except Exception as exc:  # noqa: BLE001 — logged; _stdio_closed in finally still wakes pending requests
            log("%s: stdio reader failed: %s", self.name, exc)
        finally:
            self._stdio_closed()

    def _stdio_closed(self) -> None:
        """Wake every stdio request when its child closes stdout."""
        # The stderr pipe usually reaches EOF a moment after stdout: wait for it
        # so the reason the child printed is part of the error, not a race.
        if self._stderr_thread is not None:
            try:
                self._stderr_thread.join(0.5)
            except RuntimeError:  # noqa: BLE001 — joining self/current is not fatal
                pass
        with self._lock:
            was_connected = self._connected
            self._connected = False
            if (was_connected and not self._stop and not self.connection_error):
                hint = self._stderr_hint()
                self.connection_error = ("stdio server closed stdout"
                                         + ((" — " + hint) if hint else ""))
            pending = list(self._pending.values())
            self._pending.clear()
        for response_queue in pending:
            response_queue.put(None)

    def _send_raw(self, obj, timeout=20, _retry=True):
        mid = self._next_id()
        q = queue.Queue()
        is_notification = str(obj.get("method", "")).startswith("notifications/")
        with self._lock:
            if not is_notification:
                self._pending[mid] = q
            req = {"jsonrpc": "2.0", **obj}
            if not is_notification:
                req["id"] = mid
            # 2026-07-28 is stateless: the version and client identity ride on each
            # request in `_meta` (there is no session id). Applied only after the
            # server negotiated that revision, so a 2025 server sees the same bytes.
            if self._server_protocol == LATEST_PROTOCOL and "method" in req:
                p = dict(req.get("params") or {})
                p.setdefault("_meta", {
                    "io.modelcontextprotocol/protocolVersion": LATEST_PROTOCOL,
                    "io.modelcontextprotocol/clientInfo": {"name": "longrun",
                                                           "version": "0.3.0"},
                })
                req["params"] = p
            if self.proc and self.proc.stdin:
                # JAG-bugfinder: a dead child keeps a non-None proc/stdin, but
                # writing raises BrokenPipeError. Check liveness and guard the
                # write so a crashed MCP server returns None instead of raising.
                if self.proc.poll() is not None:
                    self._pending.pop(mid, None)
                    self._connected = False
                    if not self._stop and not self.connection_error:
                        self.connection_error = "stdio server exited with code %s" \
                            % self.proc.returncode
                    return None
                try:
                    self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                    self.proc.stdin.flush()
                except (BrokenPipeError, OSError, ValueError):
                    self._pending.pop(mid, None)
                    self._connected = False
                    if not self._stop and not self.connection_error:
                        self.connection_error = "stdio server closed stdin"
                    return None
                if is_notification:
                    return None
            elif self._http_base:
                resp = self._http_call(req, timeout)
                self._pending.pop(mid, None)
                # JAG-74: a streamable-HTTP MCP session can expire server-side
                # ("Session not found"), which made every pmcp tool fail until a
                # restart. Re-initialize once and replay the call.
                if _retry and _mcp_session_expired(resp):
                    log("%s: MCP session expired — re-initializing", self.name)
                    self._http_session_id = None
                    self._connected = False
                    try:
                        self.initialize()
                    except Exception:  # noqa: BLE001 — best effort
                        pass
                    return self._send_raw(obj, timeout, _retry=False)
                if _http_transport_error(resp):
                    error = (resp.get("error") or {})
                    self._connected = False
                    code = resp.get("_http_status") or error.get("code")
                    self.connection_error = ("HTTP transport failure (%s)" % code)
                return resp
            else:
                self._pending.pop(mid, None)
                return None
        try:
            return q.get(timeout=timeout)
        except queue.Empty:
            with self._lock:
                self._pending.pop(mid, None)
            return None

    def _next_id(self):
        with self._lock:
            self._req_id += 1
            return self._req_id

    # ---- HTTP transport ----

    def _connect_http(self, url, headers=None):
        if not url.startswith("http"):
            url = "http://" + url
        self._http_base = url.rstrip("/")
        self._http_headers = {
            "Accept": "application/json, text/event-stream",
        }
        missing = []
        for k, v in (headers or {}).items():
            text, gone = _expand(v)
            missing.extend(gone)
            self._http_headers[k] = text
        if missing:
            # Never send `Bearer ${SOME_KEY}`: a server answers 400/401 about a
            # malformed header, which names the symptom and hides the cause.
            self.connection_error = _missing_credentials(missing)
            log("%s: %s", self.name, self.connection_error)
            return False
        log("%s: HTTP base = %s", self.name, self._http_base)
        return True

    @staticmethod
    def _parse_http_body(body, content_type):
        """Parse a streamable-HTTP response body (JSON or SSE data: lines)."""
        text = (body or "").strip()
        if not text:
            return None
        if "text/event-stream" in (content_type or ""):
            last = None
            for line in text.splitlines():
                if line.startswith("data:"):
                    try:
                        last = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
            return last
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None

    def _http_call(self, obj, timeout=20):
        import urllib.request as ureq
        import urllib.error as uerr
        data = json.dumps(obj).encode("utf-8")
        headers = {"Content-Type": "application/json", **self._http_headers}
        if self._http_session_id:
            headers["Mcp-Session-Id"] = self._http_session_id
        # 2026-07-28 streamable HTTP: gateways route/meter from the
        # Mcp-Method / Mcp-Name headers without reading the body, and a
        # strict 2026 server may reject a call that omits them. Sent only
        # after the server negotiated that revision, so a 2025 server
        # sees unchanged bytes.
        if self._server_protocol == LATEST_PROTOCOL and obj.get("method"):
            headers["Mcp-Method"] = _hdr_value(obj["method"])
            if obj["method"] == "tools/call":
                _tool = (obj.get("params") or {}).get("name")
                if _tool:
                    headers["Mcp-Name"] = _hdr_value(_tool)
        req = ureq.Request(self._http_base, data=data, headers=headers)
        try:
            with ureq.urlopen(req, timeout=timeout) as r:
                self._http_session_id = self._http_session_id or \
                    r.headers.get("Mcp-Session-Id")
                return self._parse_http_body(r.read().decode("utf-8"),
                                             r.headers.get("Content-Type")) \
                    or {}
        except uerr.HTTPError as e:
            try:
                response = self._parse_http_body(
                    e.read().decode(), e.headers.get("Content-Type"))
            except Exception:
                response = None
            if not isinstance(response, dict):
                response = {"error": {
                    "code": e.code, "message": "HTTP status %d" % e.code}}
            response["_http_status"] = e.code
            return response
        except Exception as e:
            return {"error": {"code": -1,
                              "message": "HTTP transport failure (%s)"
                              % type(e).__name__}}

    # ---- public session lifecycle ----

    def initialize(self):
        self.connection_error = None
        params = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "longrun", "version": "0.3.0"},
        }
        resp = self._send_raw({"method": "initialize", "params": params}, timeout=30,
                              _retry=False)
        if resp is None:
            # The child refused to answer: the reason it printed is the useful
            # part ("does not support Node v22.11.0"), not this sentence.
            hint = self._stderr_hint()
            base = self.connection_error or "initialize returned no response"
            self.connection_error = base + ((" — " + hint) if hint and hint not in base else "")
            return False
        error = resp.get("error")
        if isinstance(error, dict):
            reason = error.get("message") or error.get("code") or "unknown error"
            self.connection_error = "initialize failed: %s" % str(reason)[:180]
            return False
        result = resp.get("result")
        if not isinstance(result, dict):
            self.connection_error = "initialize returned an invalid response"
            return False
        server_ver = result.get("protocolVersion", "unknown")
        self._server_protocol = server_ver
        if server_ver not in SUPPORTED_PROTOCOLS and server_ver != "unknown":
            log("%s: protocol version %s may be incompatible", self.name, server_ver)
        # Send initialized notification
        self._send_raw({"method": "notifications/initialized"})
        self._connected = True
        self._connect_time = time.time()
        log("%s: initialized (protocol %s)", self.name, server_ver)
        return True

    def fetch_tools(self):
        self.tool_error = None
        resp = self._send_raw({"method": "tools/list"}, timeout=30)
        # A transient transport blip on a HEALTHY endpoint used to be fatal: that
        # one `_send_raw` marked the session disconnected and `start_all` reported
        # it as "enabled but not connected" until a human ran `mcp.reload`.
        # `tools/list` is idempotent and read-only, so replaying it is safe; a
        # TIMEOUT (`resp is None`) is deliberately NOT replayed — 3 x the 30 s
        # budget would stall the first tool lookup instead of failing fast.
        recovered = False
        for attempt in range(1, TOOLS_LIST_RETRIES + 1):
            if not _tools_list_retryable(resp):
                break
            wait = TOOLS_LIST_BACKOFF[min(attempt, len(TOOLS_LIST_BACKOFF)) - 1]
            log("%s: tools/list retry %d/%d (%s) in %.1fs", self.name, attempt,
                TOOLS_LIST_RETRIES, _transport_status(resp), wait)
            time.sleep(wait)
            resp = self._send_raw({"method": "tools/list"}, timeout=30)
            if not _tools_list_retryable(resp):
                recovered = resp is not None
                break
        if recovered:
            # The endpoint answered: the blip is over, so the session is live
            # again and the stale error must not outlive it (it is what the panel
            # reads to paint the client's dot).
            with self._lock:
                self._connected = True
                self.connection_error = None
        if resp is None:
            self.tool_error = "tools/list returned no response"
            return []
        error = resp.get("error")
        if isinstance(error, dict):
            reason = error.get("message") or error.get("code") or "unknown error"
            self.tool_error = "tools/list failed: %s" % str(reason)[:180]
            return []
        result = resp.get("result")
        if not isinstance(result, dict):
            self.tool_error = "tools/list returned an invalid response"
            return []
        tools = result.get("tools") or []
        if not isinstance(tools, list):
            self.tool_error = "tools/list returned an invalid tool list"
            return []
        if not tools:
            self.tool_error = "tools/list returned zero tools"
        with self._lock:
            for t in tools:
                tname = t.get("name", "unknown")
                # namespace by client name to avoid collisions
                self.tools[tname] = t
        log("%s: %d tools available", self.name, len(tools))
        return tools

    def call_tool(self, tool_name, args, timeout=120):
        """Call a tool on this client session."""
        # Normalise: if the caller uses the namespaced form "client__tool",
        # strip the prefix
        if "__" in tool_name:
            _, _, bare = tool_name.partition("__")
            tool_name = bare or tool_name
        resp = self._send_raw({
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": args or {}},
        }, timeout=timeout)
        if resp is None:
            return {"isError": True, "content": [{"type": "text", "text": "mcp call timed out"}]}
        result = resp.get("result") or {}
        if "error" in resp:
            return {"isError": True, "content": [{"type": "text", "text": str(resp["error"])}]}
        return result

    def ping(self):
        resp = self._send_raw({"method": "ping"}, timeout=10)
        return resp is not None

    def close(self):
        self._stop = True
        if self.proc:
            osutil.kill_tree(self.proc)
        self._connected = False


# ------------------------------------------------------------- manager ----

_ENV_FILE_STAMPS: dict = {}   # path -> (mtime_ns, size) last applied


def _load_env_files(paths):
    """Load KEY=VALUE lines from env files into os.environ (for ${VAR} refs).

    2026-12-26 (measured): `status()` re-ran this on EVERY poll, so the
    journal filled with "loaded env file .env" every few seconds and every
    poll paid the file reads — the visible half of the MCP respawn storm.
    A file is now applied only when its (mtime, size) stamp changes; an
    EDITED file still applies on the next call, an unchanged one costs one
    stat. Keys already in os.environ are never overwritten (unchanged rule).
    """
    for path in paths or []:
        path = os.path.expanduser(str(path))
        if not path or not os.path.isfile(path):
            continue
        try:
            st = os.stat(path)
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        if stamp is not None and _ENV_FILE_STAMPS.get(path) == stamp:
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, _, val = line.partition("=")
                    key, val = key.strip(), val.strip().strip('"').strip("'")
                    if key and key not in os.environ:
                        os.environ[key] = val
            log("loaded env file %s", path)
            if stamp is not None:
                _ENV_FILE_STAMPS[path] = stamp
        except Exception as e:
            log("env file %s: %s", path, e)


def _read_doc(path):
    """Read a YAML (or JSON) config document; {} on any failure (JAG-483).

    The parsing lives in ``dataio.read_yaml``; this keeps the local ``log()``
    for a file that IS present but cannot be parsed.
    """
    if not path or not os.path.isfile(path):
        return {}
    doc = read_yaml(path, default=None)
    if doc is None:
        log("error reading %s", path)
        return {}
    return doc


def servers_to_clients(servers):
    """Trae-style `mcpServers` dict -> internal `clients` dict (JAG-158)."""
    out = {}
    for name, s in (servers or {}).items():
        if not isinstance(s, dict):
            continue
        c = {}
        if s.get("url") or s.get("serverUrl") or s.get("type") == "http":
            c["url"] = s.get("url") or s.get("serverUrl") or ""
            if isinstance(s.get("headers"), dict):
                c["headers"] = s["headers"]
        else:
            c["command"] = s.get("command") or ""
            args = s.get("args")
            c["args"] = args if isinstance(args, list) else ([args] if args else [])
            if isinstance(s.get("env"), dict):
                c["env"] = s["env"]
        if "enabled" in s:
            c["enabled"] = bool(s["enabled"])
        if s.get("cwd"):
            c["cwd"] = s["cwd"]
        out[name] = c
    return out


def _clients_to_servers(clients):
    """Internal `clients` dict -> Trae-style `mcpServers` (for hand editing)."""
    out = {}
    for name, c in (clients or {}).items():
        if not isinstance(c, dict):
            continue
        if c.get("url"):
            s = {"url": c.get("url") or ""}
            if isinstance(c.get("headers"), dict) and c["headers"]:
                s["headers"] = c["headers"]
        else:
            s = {"command": c.get("command") or "", "args": list(c.get("args") or [])}
            if isinstance(c.get("env"), dict) and c["env"]:
                s["env"] = c["env"]
        if c.get("cwd"):
            s["cwd"] = c["cwd"]
        s["enabled"] = bool(c.get("enabled", True))
        out[name] = s
    return out


def load_doc():
    """Merged config: tracked base file + local (gitignored) user overrides.

    The local file is `config/mcp_clients.local.json` in Trae-style
    `{"mcpServers": {...}}` format; a legacy local YAML (clients schema) is
    still read for migration. Local entries override base ones by name.
    """
    base = _read_doc(CONFIG_PATH)
    if not base and os.path.exists(CONFIG_JSON_PATH):
        base = _read_doc(CONFIG_JSON_PATH)
    local = load_local_doc()
    env_files = list(base.get("env_files") or [])
    for p in (local.get("env_files") or []):
        if p not in env_files:
            env_files.append(p)
    clients = dict(base.get("clients") or {})
    clients.update(local.get("clients") or {})
    return {"env_files": env_files, "clients": clients}


def load_local_doc():
    """The user document (internal form). Canonical file = local JSON with
    `mcpServers`; entries from a legacy local YAML are merged underneath so an
    existing config is never lost, and the JSON wins on name clashes."""
    out = {"clients": {}}
    legacy = _read_doc(CONFIG_LOCAL_PATH)
    if isinstance(legacy, dict):
        if isinstance(legacy.get("clients"), dict):
            out["clients"].update(legacy["clients"])
        if legacy.get("env_files"):
            out["env_files"] = list(legacy["env_files"])
    doc = _read_doc(CONFIG_LOCAL_JSON_PATH)
    if isinstance(doc, dict):
        if isinstance(doc.get("mcpServers"), dict):
            out["clients"].update(servers_to_clients(doc["mcpServers"]))
        elif isinstance(doc.get("clients"), dict):
            out["clients"].update(doc["clients"])
        if doc.get("env_files"):
            out["env_files"] = list(doc["env_files"])
    return out


def save_local_doc(doc):
    """Persist the user document to the gitignored local JSON, mcpServers form.

    3e2ec5d94cc6: written ATOMICALLY (unique temp + ``os.replace``). This is the
    operator's per-machine MCP client config (installed servers + env_files),
    reached from the Settings panel, the marketplace install and the CLI — not a
    regenerable cache. The old truncating in-place ``open(..., "w")`` could be
    left empty by a crash between the truncate and the flush, losing every
    installed server.
    """
    payload = {"mcpServers": _clients_to_servers(doc.get("clients") or {})}
    if doc.get("env_files"):
        payload["env_files"] = doc["env_files"]
    write_json(CONFIG_LOCAL_JSON_PATH, payload, indent=2, ensure_ascii=False)
    return CONFIG_LOCAL_JSON_PATH


def ensure_local_file():
    """Create the local mcp.json (gitignored) if missing; return its path (JAG-158)."""
    if not os.path.isfile(CONFIG_LOCAL_JSON_PATH):
        save_local_doc({"clients": {}})
    return CONFIG_LOCAL_JSON_PATH


def _load_config():
    """Effective clients for the manager, from the merged document."""
    doc = load_doc()
    _load_env_files(doc.get("env_files"))
    return doc.get("clients") or {}


def runtimes():
    """Return availability of common MCP launchers on the Longrun host.

    Probed with the SAME PATH the launcher will be spawned with
    (`osutil.launcher_path`), so the panel cannot report "not installed" for a
    command the spawn would find — and cannot promise one it would miss.
    """
    path = osutil.launcher_path()
    return {c: bool(shutil.which(c, path=path))
            for c in ("npx", "node", "uvx", "python3", "docker")}


def _command_available(command: str, env: dict | None = None) -> bool:
    """Check a launcher using the environment that its client will inherit."""
    launch_env = dict(os.environ)
    if isinstance(env, dict):
        launch_env.update(env)
    return bool(shutil.which(command, path=osutil.launcher_path(launch_env)))


class MCPClientManager:
    """Manages all external MCP client sessions."""

    def __init__(self):
        self.sessions = {}        # name -> MCPSession
        self._lock = threading.RLock()
        self._started = False
        # JAG-464: last CONNECT error per client, so the panel can say WHY a server is
        # down instead of showing a bare "0 tool" next to a red dot.
        self._errors = {}

    def _ensure_config(self):
        """Create default config if neither file exists."""
        if not os.path.exists(CONFIG_PATH) and not os.path.exists(CONFIG_JSON_PATH):
            default = {
                "clients": {
                    "example-filesystem": {
                        "command": "npx",
                        "args": ["-y", "@modelcontextprotocol/server-filesystem",
                                 os.path.expanduser("~")],
                        "enabled": False,
                    },
                }
            }
            try:
                import yaml
                os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
                with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                    yaml.safe_dump(default, f, sort_keys=False, allow_unicode=True,
                                   default_flow_style=False)
                log("created default config: %s", CONFIG_PATH)
            except ImportError:
                with open(CONFIG_JSON_PATH, "w", encoding="utf-8") as f:
                    json.dump(default, f, indent=2, ensure_ascii=False)
                log("created default config: %s", CONFIG_JSON_PATH)

    def _start_one(self, name, cfg, offline):
        """Connect ONE MCP client and return ``(session, error, note)``.

        2026-12-15 (boot speed): the connects run in parallel threads, so
        startup is ~max(latency) instead of ~sum(latency) — sequential
        handshakes cost ~4 s (github TLS ~2 s, chrome-devtools spawn ~1 s).
        No state is shared: results are applied to `sessions`/`_errors` by the
        caller in CONFIG order, so registration order is unchanged.
        """
        if not cfg.get("enabled", True):
            return None, None, "disabled"
        if offline and cfg.get("url"):
            err = "offline (LONGRUN_OFFLINE=1): network client not started"
            return None, err, "offline"
        session = MCPSession(name, cfg)
        try:
            ok = False
            if cfg.get("command") and cfg.get("args") is not None:
                # Resolve with this client's environment, not an SSH shell.
                if not _command_available(str(cfg.get("command")), cfg.get("env")):
                    return None, ("command not found on PATH: %s"
                                  % cfg.get("command")), "missing"
                ok = session._connect_stdio(
                    cfg["command"], list(cfg.get("args", [])),
                    cfg.get("env", {}))
            elif cfg.get("url"):
                ok = session._connect_http(cfg["url"], cfg.get("headers"))
            if not ok:
                return None, (getattr(session, "connection_error", None)
                              or "transport connect failed"), "failed"
            if not session.initialize():
                session.close()
                return None, (getattr(session, "connection_error", None)
                              or "initialize failed"), "init-failed"
            tools = session.fetch_tools()
            err = None
            if not tools:
                detail = (getattr(session, "tool_error", None)
                          or "tools/list returned zero tools")
                connection_error = getattr(session, "connection_error", None)
                err = ("%s (%s)" % (detail, connection_error)
                       if connection_error else detail)
            if not session.connected:
                err = err or "disconnected during startup"
                return session, err, "disconnected"
            return session, err, "connected"
        except Exception as e:
            try:
                session.close()
            except Exception:  # noqa: BLE001 — close cleanup must not mask the startup error returned below
                pass
            return None, str(e)[:200], "exception"

    def start_all(self):
        """Start all enabled MCP client sessions (connects in parallel)."""
        # 2026-11-18 (A54 round 105): `LONGRUN_OFFLINE=1` is the promise the battery
        # makes ("no live model, network, or server"), and it was only honoured by
        # `model/rllm.local_models`. Measured: with the battery's own env, 2 of 10
        # runs still opened a socket to the github MCP server (HTTP 429) and the test
        # stayed green only because this client fails OPEN.
        # Only the NETWORK transports are skipped: a stdio client is a local
        # subprocess (the plugin tests start their own fake server), so blocking it
        # would break the hermetic cases it is meant to protect.
        offline = str(os.environ.get("LONGRUN_OFFLINE") or "").strip().lower() \
            in ("1", "true", "yes", "on")
        with self._lock:
            if self._started:
                return
            self._ensure_config()
            configs = _load_config()
            self._errors.clear()
            results = {}

            def _run(nm, cfg):
                results[nm] = self._start_one(nm, cfg, offline)

            workers = [threading.Thread(target=_run, args=(n, c))
                       for n, c in configs.items()]
            for w in workers:
                w.start()
            for w in workers:
                w.join()
            for name in configs:
                sess, err, note = results[name]
                if sess is not None:
                    self.sessions[name] = sess
                if note == "disabled":
                    log("%s: disabled, skipping", name)
                elif note == "disconnected":
                    self._errors[name] = err
                    log("%s: disconnected during startup (%s)", name,
                        self._errors.get(name))
                elif err is not None:
                    self._errors[name] = err
                    log("%s: %s", name, err)
                elif note == "connected":
                    log("%s: connected with %d tools", name, len(sess.tools))
            self._started = True
            self._register_as_tools()

    def _register_as_tools(self):
        """Register each external MCP tool as a harness tool in the registry.

        Each external tool gets a synthetic entry named `client__toolname` so
        there are no name collisions. The approval policy is 'required' by
        default (configurable in tools.yaml).
        """
        # JAG-462: derive the registry from the LIVE sessions (the source of truth)
        # instead of the `_tool_prefix` index. That index is written ONCE at connect
        # time from `session.tools`; when the gateway's first `tools/list` came back
        # empty, the index stayed empty FOREVER and the ENTIRE MCP surface silently
        # vanished from the agent's tool list (`registry._external_tools()` only calls
        # `start_all` when `sessions` is EMPTY, so nothing ever repaired it). Live
        # evidence: the agent answered "no external MCP servers are active" while the
        # gateway was connected with 26 tools.
        with self._lock:
            live_tools = {}
            # Round 50 (arXiv:2611.21577 — tool-provider misbinding): the PROVIDER
            # is part of the identity, and `client__tool` is only unambiguous while
            # the client key is unique after lowercasing and never carries the `__`
            # separator. Two keys that differ only by case used to collapse onto
            # the same name and the LAST writer won silently; a key containing
            # `__` can spell another client's namespace. Both are refused here,
            # loudly, instead of being resolved by dict order.
            owners = {}
            for cname, session in list(self.sessions.items()):
                if not getattr(session, "connected", True):
                    continue
                key = str(cname).strip().lower()
                if "__" in key:
                    self._errors.setdefault(
                        cname, "client name contains '__', the provider separator — "
                               "rename it so a call cannot be misbound to another server")
                    log("%s: %s", cname, self._errors[cname])
                    continue
                prev = owners.get(key)
                if prev is not None and prev != cname:
                    self._errors.setdefault(
                        cname, "provider name collides with %r after lowercasing — "
                               "rename one of them so a call cannot be misbound"
                               % prev)
                    log("%s: %s", cname, self._errors[cname])
                    continue
                owners[key] = cname
                for tname, tspec in list(
                        (getattr(session, "tools", None) or {}).items()):
                    if not tspec:
                        continue
                    # Keep original client key for dispatch; normalize only namespace.
                    full_name = "%s__%s" % (str(cname).strip().lower(), tname)
                    live_tools[full_name] = {
                        "name": full_name,
                        "enabled": True,
                        "approval": "required",
                        "allowed": True,
                        "description": (tspec.get("description", "") +
                                        " [external MCP: %s/%s]" % (cname, tname)),
                        "inputSchema": tspec.get("inputSchema") or {},
                        "client_name": cname,
                        "original_name": tname,
                    }
            with _EXTERNAL_TOOLS_LOCK:
                _EXTERNAL_TOOLS.clear()
                _EXTERNAL_TOOLS.update(live_tools)

    def list_external_tools(self):
        """Return all external tools as registry-compatible entries."""
        # Rebuild from active sessions so tools from an exited child disappear.
        try:
            self._register_as_tools()
        except Exception:  # noqa: BLE001 — never break a tool listing
            pass
        with _EXTERNAL_TOOLS_LOCK:
            return list(_EXTERNAL_TOOLS.values())

    def call_external(self, full_name, args, run_id=None):
        """Call an external MCP tool by its full namespaced name."""
        with self._lock:
            with _EXTERNAL_TOOLS_LOCK:
                info = _EXTERNAL_TOOLS.get(full_name)
            session = self.sessions.get(info["client_name"]) if info else None
            if not info:
                return {"ok": False, "error": "unknown external tool: %s" % full_name}
            if not session or not getattr(session, "connected", True):
                return {"ok": False,
                        "error": "MCP client %r not connected" % info["client_name"]}
        if not session:
            return {"ok": False, "error": "MCP client %r not connected" % info["client_name"]}
        result = session.call_tool(info["original_name"], args)
        content = result.get("content") or []
        texts = [c.get("text", "") for c in content if c.get("type") == "text"]
        is_err = result.get("isError", False)
        return {
            "ok": not is_err,
            "tool": full_name,
            "stdout": "\n".join(texts),
            "stderr": "",
            "exit_code": 1 if is_err else 0,
            "backend": "mcp(%s)" % info["client_name"],
            "sandboxed": False,
            "external": True,
        }

    def disconnect_all(self):
        # JAG-237: `start_all` (another request thread) inserts into
        # `self.sessions` under `self._lock`; iterating it here WITHOUT the lock
        # raised "dictionary changed size during iteration" (live repro:
        # POST /api/mcp/reload racing a start). Snapshot + clear atomically, then
        # close the sessions outside the lock so a slow kill_tree never blocks.
        with self._lock:
            sessions = list(self.sessions.values())
            self.sessions.clear()
            with _EXTERNAL_TOOLS_LOCK:
                _EXTERNAL_TOOLS.clear()
            self._started = False
        for session in sessions:
            session.close()

    def status(self):
        """Effective client view: configured entries (connected or not) merged
        with live session state — single source for the API/UI (JAG-108)."""
        # Report the external tool count from active sessions, not stale registrations.
        try:
            self._register_as_tools()
        except Exception:  # noqa: BLE001
            pass
        configs = _load_config() or {}
        with self._lock:
            sessions = self.sessions.copy()
            errors = self._errors.copy()
        clients = {}
        for name, cfg in configs.items():
            s = sessions.get(name)
            clients[name] = {
                "connected": bool(s and s.connected),
                "tools": len(s.tools) if s else 0,
                "uptime": round(time.time() - s._connect_time, 1)
                if (s and s._connect_time) else 0,
                "enabled": bool(cfg.get("enabled", True)),
                "transport": "stdio" if cfg.get("command")
                else ("http" if cfg.get("url") else "?"),
                "command": cfg.get("command"),
                "args": cfg.get("args"),
                "url": cfg.get("url"),
                # JAG-464: WHY it is down + whether the launcher even exists here.
                "error": (errors.get(name)
                          or (getattr(s, "connection_error", None) if s else None)),
                "launcher": (cfg.get("command") or None) if cfg.get("command") else None,
                "launcher_ok": (_command_available(str(cfg.get("command")), cfg.get("env"))
                                if cfg.get("command") else None),
            }
        for name, s in sessions.items():
            clients.setdefault(name, {
                "connected": s.connected, "tools": len(s.tools),
                "uptime": round(time.time() - s._connect_time, 1)
                if s._connect_time else 0,
                "enabled": True, "transport": "?",
                "error": (errors.get(name)
                          or getattr(s, "connection_error", None))})
        with _EXTERNAL_TOOLS_LOCK:
            external_tool_count = len(_EXTERNAL_TOOLS)
        return {"clients": clients, "external_tools": external_tool_count,
                "started": bool(self._started),
                "runtime": runtimes(),
                "config": CONFIG_PATH, "local_config": CONFIG_LOCAL_JSON_PATH}


# Module-level registry of external tools (populated by the manager)
_EXTERNAL_TOOLS = {}
_EXTERNAL_TOOLS_LOCK = threading.RLock()

# Singleton
_manager = None


def get_manager():
    global _manager
    if _manager is None:
        _manager = MCPClientManager()
    return _manager


def list_tools():
    """Convenience: get all external tools from the singleton manager."""
    return get_manager().list_external_tools()


def call_tool(full_name, args, run_id=None):
    # Browser gate (gap G3): payment/checkout via browser-automation MCP
    # servers is refused by design at this choke point — see browser_gate.
    try:
        from longrun.interop import browser_gate
        _ok, _reason = browser_gate.check(full_name, args)
        if not _ok:
            return {"ok": False, "error": _reason, "refused_by": "browser_gate"}
    except Exception:  # noqa: BLE001 — a broken gate must not block non-browser tools
        pass
    return get_manager().call_external(full_name, args, run_id)


def status():
    return get_manager().status()


def start():
    return get_manager().start_all()


def reload():
    """Tear down every session and re-read the config, so user edits apply
    without a server restart (JAG-108)."""
    m = get_manager()
    m.disconnect_all()
    m.start_all()
    return m.status()


def missing_credentials(spec):
    """The `${VAR}` names this client spec still cannot resolve on this host.

    Scans exactly the fields the transports expand at connect time (`args` and
    `env` for stdio, `headers` for HTTP) so "has its key" here means the same
    thing it means there. The env files the MCP config declares are loaded
    first, so a key that lives in `.env` counts as present.
    """
    try:
        _load_env_files((load_doc() or {}).get("env_files"))
    except Exception:  # noqa: BLE001 — a missing env file must not block the check
        pass
    out = []

    def _scan(value):
        for m in _ENV_REF_RE.finditer(str(value or "")):
            name = m.group(1) or m.group(2)
            if name and name not in os.environ and name not in out:
                out.append(name)

    spec = spec or {}
    for value in (spec.get("args") or []):
        _scan(value)
    for value in (spec.get("env") or {}).values():
        _scan(value)
    for value in (spec.get("headers") or {}).values():
        _scan(value)
    return out


def _local_doc_with_env_files():
    """The user document, keeping the env-file list the merged one declares."""
    doc = load_local_doc()
    if not doc.get("env_files"):
        doc["env_files"] = list((load_doc() or {}).get("env_files") or [])
    return doc


def activate_clients(specs):
    """Enable these clients, reload ONCE, and make their tools reachable.

    `specs` is `{name: internal_spec}` (what a plugin member carries). An entry
    that ALREADY exists in the merged config keeps its own command/args/url/
    headers/env: a package is the source of a NEW client, never a way to clobber
    one the operator fixed by hand — only `enabled` is set. Returns
    `{name: {enabled, connected, tools, error, enabled_tools}}`.
    """
    merged = (load_doc() or {}).get("clients") or {}
    doc = _local_doc_with_env_files()
    wanted = []
    for name, spec in (specs or {}).items():
        name = str(name or "").strip()
        if not name:
            continue
        entry = dict(merged.get(name) or {})
        if not entry:
            entry = {k: spec[k] for k in ALLOWED_CLIENT_KEYS if k in (spec or {})}
        entry["enabled"] = True
        doc["clients"][name] = entry
        wanted.append(name)
    if not wanted:
        return {}
    save_local_doc(doc)
    st = reload()
    clients = st.get("clients") or {}
    out = {}
    for name in wanted:
        c = clients.get(name) or {}
        out[name] = {
            "enabled": bool(c.get("enabled", True)),
            "connected": bool(c.get("connected")),
            "tools": int(c.get("tools") or 0),
            "error": c.get("error") or "",
            "enabled_tools": _enable_client_tools(name) if c.get("connected") else [],
        }
    return out


def set_client_enabled(name, enabled):
    """Turn ONE existing client on/off in the local config, spec untouched.

    Used to restore a pre-existing server that a plugin enabled: uninstalling
    the plugin must leave the machine as it found it.
    """
    name = str(name or "").strip()
    merged = (load_doc() or {}).get("clients") or {}
    if not name or name not in merged:
        return {"ok": False, "error": "unknown client: %s" % (name or "<empty>")}
    doc = _local_doc_with_env_files()
    doc["clients"][name] = {k: merged[name][k] for k in ALLOWED_CLIENT_KEYS
                            if k in merged[name]}
    doc["clients"][name]["enabled"] = bool(enabled)
    save_local_doc(doc)
    st = reload()
    return {"ok": True, "name": name, **(st.get("clients") or {}).get(name, {})}


def test_client(spec):
    """Connect a candidate client WITHOUT persisting it; report the tools.

    Lets the UI validate a stdio command / HTTP url before saving it.

    cf2025b11c29: a caller may pass just `{"name": "<client>"}` — the MCP tool does — and
    then the spec has to be RESOLVED from the merged config (tracked file +
    gitignored local). It used to look for `command`/`url` on that bare name and
    answered "command (stdio) or url (http) required" for clients that exist,
    which made `mcp.test` useless for every configured server.
    """
    cfg = dict(spec or {})
    nm = str(cfg.get("name") or "").strip()
    known = (load_doc().get("clients") or {})
    if nm in known:
        # 2026-11-15: a caller may hand back a REDACTED client row — the WebUI's
        # test button posts `status()`'s row, which carries url/command/args but
        # never `headers` (a settings panel must not echo secrets). Replacing the
        # stored spec with that row dropped the Authorization header, so every
        # authenticated HTTP server tested from the panel answered
        # "initialize failed: HTTP status 401" while `mcp.test {"name": ...}`
        # worked. Layer the supplied keys OVER the stored spec: a URL/args edit
        # still takes effect, credentials survive unless explicitly overridden.
        stored = dict(known[nm] or {})
        stored.update({k: v for k, v in cfg.items() if k != "name"})
        cfg = stored
        cfg["name"] = nm
    elif nm and not cfg.get("command") and not cfg.get("url"):
        return {"ok": False, "error": "unknown MCP client %r" % nm,
                "clients": sorted(known)}
    session = MCPSession("__test__", cfg)
    try:
        if cfg.get("command"):
            ok = session._connect_stdio(cfg["command"], list(cfg.get("args") or []),
                                        cfg.get("env") or {})
        elif cfg.get("url"):
            ok = session._connect_http(cfg["url"], cfg.get("headers") or {})
        else:
            return {"ok": False, "error": "command (stdio) or url (http) required"}
        if not ok:
            return {"ok": False, "error": (session.connection_error
                                           or "transport connect failed")}
        if not session.initialize():
            return {"ok": False, "error": (session.connection_error
                                             or "initialize failed")}
        tools = session.fetch_tools()
        names = [t.get("name") for t in tools]
        return {"ok": True, "count": len(names), "tools": names}
    except Exception as e:  # noqa: BLE001 — a bad spec must never crash the API
        return {"ok": False, "error": str(e)}
    finally:
        try:
            session.close()
        except Exception:  # noqa: BLE001
            pass


def _filesystem_directory_error(spec: dict) -> str | None:
    """Reject filesystem MCP specs that omit or retain the preset path placeholder."""
    args = spec.get("args") or []
    package_name = "@modelcontextprotocol/server-filesystem"
    package_index = next((
        index for index, arg in enumerate(args)
        if isinstance(arg, str)
        and (arg == package_name or arg.startswith(package_name + "@"))
    ), None)
    if package_index is None:
        return None
    directories = args[package_index + 1:]
    if not directories or any(
            not isinstance(directory, str) or not directory.strip()
            or re.fullmatch(r"<[^<>]+>", directory.strip())
            for directory in directories):
        return "filesystem MCP requires an explicit allowed directory"
    return None


def _enable_client_tools(name):
    """8c3560b9e7a0: make a freshly installed client's tools REACHABLE by the model.

    External MCP tools are opt-in (JAG-80): they default to `enabled: False`, so an
    install used to report success while the model never saw a single tool. Enable
    exactly THIS client's names through the existing policy owner (the gitignored
    `data/tools.overlay.yaml`, never `config/tools.yaml`) and keep approval
    `required`, so each call is still gated. Returns the enabled names.
    """
    try:
        import copy
        from longrun.tools import registry
        prefix = str(name) + "__"
        # Serve the external tool list HERE — this module owns the MCP sessions and
        # `list_tools()`; `registry._external_tools()` merely wraps it, so reaching
        # back into registry was a needless cross-module private reach (and a
        # mutual dependency).
        mgr = get_manager()
        if not mgr.sessions:
            mgr.start_all()
        names = sorted(t["name"] for t in list_tools() if t["name"].startswith(prefix))
        if not names:
            return []
        cfg = copy.deepcopy(registry.load_config())
        tools_cfg = cfg.setdefault("tools", {})
        for full in names:
            entry = tools_cfg.setdefault(full, {})
            entry["enabled"] = True
            entry.setdefault("approval", "required")
        registry.save_config(cfg)
        return names
    except Exception:  # noqa: BLE001 — an install must never fail on policy
        return []


def upsert_client(name, spec):
    """Add or update a client in the LOCAL config and reload (JAG-108).

    Only whitelisted keys are accepted; the name must be a safe identifier.
    Persisting to the local file keeps secrets out of the tracked repo.
    8c3560b9e7a0: the tools the client exposes are ENABLED in the same call — without that
    step `mcp.upsert` was a no-op the model could never use.
    """
    name = str(name or "").strip()
    if not _NAME_RE.match(name):
        return {"error": "invalid name: use letters/digits/._- (start alnum)"}
    if not isinstance(spec, dict):
        return {"error": "spec must be an object"}
    if not spec.get("command") and not spec.get("url"):
        return {"error": "either command+args (stdio) or url (http) is required"}
    if spec.get("args") is not None and not isinstance(spec.get("args"), list):
        return {"error": "args must be a list"}
    directory_error = _filesystem_directory_error(spec)
    if directory_error:
        return {"error": directory_error}
    doc = load_local_doc()
    entry = doc["clients"].get(name) or {}
    for k in ALLOWED_CLIENT_KEYS:
        if k in spec and spec[k] is not None:
            entry[k] = spec[k]
    entry.setdefault("enabled", True)
    doc["clients"][name] = entry
    path = save_local_doc(doc)
    st = reload()
    return {"ok": True, "name": name, "path": path, "client": entry,
            "enabled_tools": _enable_client_tools(name), **st}


def _remove_from_legacy_yaml(name):
    """Drop `name` from the legacy local YAML, in place, atomically.

    `load_local_doc` merges that file UNDER the canonical JSON, so a
    removal that only rewrites the JSON leaves a YAML-only client
    defined: it reappears at the next load while the removal answered
    ok. The RAW document is rewritten (never the merged one), so sibling
    clients and the other top-level keys (env_files) survive untouched.
    Returns True when the file defined the name.
    """
    legacy = _read_doc(CONFIG_LOCAL_PATH)
    if not isinstance(legacy, dict):
        return False
    clients = legacy.get("clients")
    if not isinstance(clients, dict) or name not in clients:
        return False
    clients.pop(name)
    write_text(CONFIG_LOCAL_PATH, dump_yaml(legacy))
    return True


def remove_client(name):
    """Remove a user client (or disable a base one) and reload (JAG-108).

    A removal is total or it is a lie: the name is dropped from EVERY
    local source that defines it (the legacy YAML first, then the
    canonical JSON), because the loader merges them all. A SHIPPED
    client cannot be deleted out of its tracked file, so it is disabled
    instead — and that verdict is decided BEFORE the local files are
    consulted: a local override of a shipped client is a disable, never
    a delete, and repeating the removal keeps it disabled. The disable
    override preserves the spec it overrides. A name that exists
    nowhere writes NEITHER file (no silent migration as a side effect).
    """
    name = str(name or "").strip()
    if not name:
        return {"error": "name required"}
    base = _read_doc(CONFIG_PATH) or {}
    if not base and os.path.exists(CONFIG_JSON_PATH):
        base = _read_doc(CONFIG_JSON_PATH) or {}
    is_shipped = name in (base.get("clients") or {})
    doc = load_local_doc()
    if not is_shipped and name not in doc["clients"]:
        return {"ok": False, "name": name, **reload()}
    try:
        _remove_from_legacy_yaml(name)
    except OSError as e:
        # The JSON is NOT saved: a half-done removal that still answers
        # would leave the client defined in one source and gone in the
        # other, which is exactly the resurrection this fix removes.
        return {"error": f"legacy local config not updated: {e}"}
    deleted = False
    if is_shipped:
        entry = dict(doc["clients"].get(name)
                     or base["clients"].get(name) or {})
        entry["enabled"] = False
        doc["clients"][name] = entry
    else:
        doc["clients"].pop(name, None)
        deleted = True
    save_local_doc(doc)
    st = reload()
    if deleted:
        # The Marketplace RECORD must not outlive the client: without this a delete
        # here left the catalogue advertising "installed" until the next read
        # reconciled it (2026-11-15). Best-effort — a delete never fails on a record.
        try:
            from longrun.core import market as _market
            for _id in ("mcp/" + name, "connector/" + name):
                _market.forget(_id)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "name": name, **st}
