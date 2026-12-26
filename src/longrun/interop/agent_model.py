"""Agent-as-model — Longrun addressable as an OpenAI-compatible chat model.

The metaharness pattern the plan's G6 closes: an AGENT that another client can
call AS A MODEL. Longrun already CONSUMES harnesses as providers
(`config/providers.yaml` `kind: harness`) and exposes itself as MCP TOOLS
(`interop/mcp_server.py`); what was missing is the MODEL surface — an external
OpenAI client (or another harness) may point its base URL here, name one Longrun
session, and get a normal completion back.

    POST /v1/chat/completions
    {"model": "...", "session": "<longrun session id>",
     "messages": [{"role": "user", "content": "..."}]}

It runs EXACTLY ONE turn on that session through the SAME detached worker a WebUI
or Telegram turn uses (`core/httpapi.start_session_turn`), so the transcript,
tool cards, events, approvals and metrics are identical — never a parallel
implementation — and returns the CANONICAL reply (`chat.final`) in the OpenAI
shape (`choices[0].message.content` + `usage`).

OFF BY DEFAULT. While `config/tools.yaml` `agent_model.enabled` is false `handle`
returns False for every path, so the route does not exist and the HTTP
dispatcher's own 404 stands: a default checkout is byte-for-byte unchanged. When
opted in it still rides the SAME bearer gate as every other path (the dispatcher
runs `check_auth` before `api_v02.handle`).

Scope (no poetic licence): ADDITIVE. This module only READS the turn's terminal
events and echoes a reply; it never changes when a run closes or retries. The
only non-streaming form is implemented — a `stream: true` request is refused
loudly rather than answered with a body the caller cannot parse.

Stdlib only.
"""
import threading
import time
import uuid

#: The OpenAI chat route. Declared ONCE (this constant); the dispatcher and the
#: acceptance pin both read it.
ROUTE = "/v1/chat/completions"

#: `config/tools.yaml` `agent_model` block. `enabled: false` = the shipped
#: default (the route is absent); `timeout_secs` bounds the wait for the turn.
DEFAULTS = {
    "enabled": False,
    "timeout_secs": 300,
}


def config(override=None):
    """Effective `agent_model` config — the ONE reader (`registry.section_config`).

    Lazy import: `interop` is a leaf package and must not pull the tool registry
    (and its whole import graph) merely by being imported.
    """
    from longrun.tools import registry
    return registry.section_config("agent_model", DEFAULTS, override)


def enabled():
    """True only when the operator opted in (`agent_model.enabled`)."""
    try:
        return bool(config().get("enabled"))
    except Exception:  # noqa: BLE001 — a broken config means the route is OFF
        return False


# ------------------------------------------------------------------ helpers --

def pick_user_message(messages):
    """The TEXT of the LAST `user` message, or "" when there is none.

    OpenAI `content` is either a plain string or a list of parts
    (`{"type": "text", "text": ...}`); both are accepted so a modern SDK client
    works unchanged. Only the last user turn is taken: prior turns already live
    in the session's own transcript, so the prompt is not duplicated.
    """
    if not isinstance(messages, list):
        return ""
    for m in reversed(messages):
        if not isinstance(m, dict) or str(m.get("role") or "") != "user":
            continue
        content = m.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") in (None, "text"):
                    text = part.get("text")
                    if isinstance(text, str):
                        parts.append(text)
            return "".join(parts)
        # Non-text content (a dict / number / bool) is NOT a prompt: refuse
        # it (empty -> the caller's 400) instead of stringifying a Python
        # repr into the session's transcript.
        return ""
    return ""


def completion_response(model, text, tokens=None, created=None):
    """The OpenAI-shaped non-streaming body for ONE finished turn.

    `usage` carries the turn's TOTAL token count (`chat.final.tokens`). The
    prompt/completion split is not on the wire, so it is reported 0 rather than
    invented — a caller that needs the split must compute it itself.
    """
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    if isinstance(tokens, (int, float)) and tokens >= 0:
        usage["total_tokens"] = int(tokens)
    return {
        "id": "chatcmpl-" + uuid.uuid4().hex,
        "object": "chat.completion",
        "created": int(created if created is not None else time.time()),
        "model": model or "longrun",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": text or ""},
            "finish_reason": "stop",
        }],
        "usage": usage,
    }


def error_body(message, type_="invalid_request_error", code=None):
    """The OpenAI error envelope."""
    err = {"message": str(message), "type": str(type_)}
    if code:
        err["code"] = str(code)
    return {"error": err}


# ---------------------------------------------------------------- collector --

class _TurnCollector:
    """Capture ONE turn's terminal frames for `sid`, then release the waiter.

    The sibling of the Telegram channel's per-turn collector, reduced to the
    minimum an HTTP call needs. Registered with `events.add_listener` BEFORE the
    turn starts, so the terminal frame can never be missed. `__call__` runs on
    the publisher thread and only stores + notifies — it never blocks it.

    `turn_id` disambiguates a concurrent turn on the SAME session: an event that
    carries a DIFFERENT turn id is ignored. An event with no turn id is accepted
    (the lock serialises turns, so the `on_finish` timing still picks the right
    reply).
    """

    def __init__(self, sid, turn_id):
        self.sid = sid
        self.turn_id = turn_id
        self._cv = threading.Condition()
        self.text = None
        self.tokens = None
        self.stop_reason = None
        self.error = None
        self.parked = False
        self.status = None

    def _mine(self, event):
        if not isinstance(event, dict) or event.get("session") != self.sid:
            return False
        tid = event.get("turn_id")
        return tid is None or tid == self.turn_id

    def __call__(self, event):
        if not self._mine(event):
            return
        kind = event.get("kind")
        with self._cv:
            if kind == "chat.final":
                if event.get("text") is not None:
                    self.text = str(event.get("text"))
                if event.get("tokens") is not None:
                    self.tokens = event.get("tokens")
                if event.get("stop_reason") is not None:
                    self.stop_reason = event.get("stop_reason")
            elif kind == "chat.error":
                if self.error is None:
                    self.error = str(event.get("error") or "the turn failed")
            elif kind == "chat.parked":
                self.parked = True

    def finish(self, status):
        """The worker's `on_finish` callback — the turn reached its end."""
        with self._cv:
            self.status = status
            self._cv.notify_all()

    def wait(self, timeout):
        with self._cv:
            self._cv.wait_for(lambda: self.status is not None, timeout=timeout)
            return self.status


# ------------------------------------------------------------------ the run --

def _run_turn(sid, message, model, timeout):
    """Run ONE turn on `sid` and return `(status, payload)`.

    Starts the SAME detached worker a WebUI/Telegram turn uses (carrying OUR
    `turn_id`, so the collector can only see OUR turn) with `on_finish` as the
    reliable terminal signal, and reads the canonical reply from `chat.final`.
    """
    from longrun.core import events
    from longrun.core import httpapi

    turn_id = uuid.uuid4().hex
    coll = _TurnCollector(sid, turn_id)
    events.add_listener(coll)
    try:
        res = httpapi.start_session_turn(sid, message, model=model,
                                         turn_id=turn_id, on_finish=coll.finish)
        if not res.get("ok"):
            return (int(res.get("status") or 500),
                    error_body(res.get("error") or "the turn could not be started",
                               "server_error"))
        status = coll.wait(timeout)
    finally:
        events.remove_listener(coll)
    if status is None:
        return 504, error_body(
            "timed out after %ss waiting for the turn; it is still running on "
            "session %s" % (int(timeout), sid), "server_error", "turn_timeout")
    if coll.parked:
        return 503, error_body(
            "the turn parked (service is restarting); it resumes on boot",
            "server_error", "turn_parked")
    if status == "failed" or coll.error:
        return 502, error_body(coll.error or "the turn failed", "server_error",
                               "turn_failed")
    if coll.text is None:
        return 502, error_body("the turn finished without a persisted reply",
                               "server_error", "turn_no_reply")
    return 200, completion_response(model, coll.text, tokens=coll.tokens)


def _serve(body):
    """Validate an OpenAI request and run the turn — `(status, payload)`.

    Every refusal happens BEFORE a turn is started, so a malformed request never
    burns a model call.
    """
    if not isinstance(body, dict):
        body = {}
    if body.get("stream"):
        return 400, error_body(
            "streaming is not supported by this endpoint; retry with stream=false",
            "invalid_request_error", "stream_unsupported")
    sid = str(body.get("session") or "").strip()
    if not sid:
        return 400, error_body("'session' is required (the Longrun agent to address)",
                               "invalid_request_error", "session_required")
    message = pick_user_message(body.get("messages"))
    if not message.strip():
        return 400, error_body("'messages' must include a non-empty user message",
                               "invalid_request_error", "message_required")
    from longrun.memory.stores import load_session
    sess = load_session(sid)
    if sess is None:
        return 404, error_body("unknown session %r" % (sid,),
                               "invalid_request_error", "session_not_found")
    model = body.get("model") or sess.get("model") or "longrun"
    try:
        timeout = float(config().get("timeout_secs") or DEFAULTS["timeout_secs"])
    except (TypeError, ValueError):
        timeout = float(DEFAULTS["timeout_secs"])
    return _run_turn(sid, message, model, timeout)


# --------------------------------------------------------------- HTTP glue --

def handle(handler, method, path, qs, body):
    """Serve `POST /v1/chat/completions` when the feature is enabled.

    Returns True when this module produced the response. When DISABLED (the
    shipped default) it returns False for EVERY path, so the route does not exist
    and the dispatcher's own 404 is what the caller sees.
    """
    if not enabled() or path != ROUTE:
        return False
    if method != "POST":
        handler._send(405, error_body("method not allowed", "invalid_request_error",
                                      "method_not_allowed"))
        return True
    try:
        status, payload = _serve(body or {})
    except Exception as exc:  # noqa: BLE001 - a broken turn start must ANSWER
        # (an OpenAI 500), never raise into the dispatcher and fall through
        # to a second, wrong handler for a route this module already claimed.
        handler._send(500, error_body("agent-as-model failed: %s" % (exc,),
                                      "server_error", "agent_model_error"))
        return True
    handler._send(status, payload)
    return True
