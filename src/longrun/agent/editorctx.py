"""Editor context: what the CLIENT editor can see, handed to the next turn.

The one capability a code editor brings that a chat box cannot: the cursor, the
selected text, the language and the diagnostics for the open file. Longrun keeps
ONE slot per session, in memory, with a TTL — it is live state, not a transcript,
so it is never written to the session file and a restart simply empties it.
"""
import threading
import time

TTL_SECS = 900
MAX_SELECTION = 8000
MAX_DIAGNOSTICS = 30
MAX_FILE = 400
MAX_MESSAGE = 300
SEVERITIES = ("error", "warning", "info")

_LOCK = threading.Lock()
_STATE = {}


def _now():
    return time.time()


def _line_of(value):
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def normalize(payload):
    """Validate one client payload; raise ValueError on a shape we cannot use."""
    if not isinstance(payload, dict):
        raise ValueError("body must be an object")
    file = payload.get("file")
    if not isinstance(file, str) or not file.strip():
        raise ValueError("file required")
    file = file.strip()
    if len(file) > MAX_FILE:
        raise ValueError("file too long")
    language = str(payload.get("language") or "")[:40]
    selection = payload.get("selection")
    selection = selection if isinstance(selection, str) else ""
    if len(selection) > MAX_SELECTION:
        selection = selection[:MAX_SELECTION] + "\n…[truncated]"
    diags = []
    raw = payload.get("diagnostics")
    if isinstance(raw, list):
        for d in raw:
            if not isinstance(d, dict):
                continue
            sev = str(d.get("severity") or "info").lower()
            diags.append({
                "line": _line_of(d.get("line")),
                "severity": sev if sev in SEVERITIES else "info",
                "message": str(d.get("message") or "")[:MAX_MESSAGE],
                "source": str(d.get("source") or "")[:40],
            })
            if len(diags) >= MAX_DIAGNOSTICS:
                break
    return {
        "file": file, "language": language, "selection": selection,
        "start_line": _line_of(payload.get("start_line")),
        "end_line": _line_of(payload.get("end_line")),
        "diagnostics": diags, "reason": str(payload.get("reason") or "")[:200],
    }


def put(sid, payload):
    """Store one payload for a session; returns the stored state."""
    state = normalize(payload)
    state["at"] = _now()
    with _LOCK:
        _STATE[sid] = state
    return state


def get(sid):
    """The live state for a session, or None when absent or expired."""
    with _LOCK:
        state = _STATE.get(sid)
        if state and _now() - float(state.get("at") or 0) > TTL_SECS:
            _STATE.pop(sid, None)
            return None
    return state


def clear(sid):
    with _LOCK:
        return _STATE.pop(sid, None) is not None


def describe(sid):
    """The GET payload: presence, the state, and the remaining lifetime."""
    state = get(sid)
    if not state:
        return {"session": sid, "present": False, "state": None, "expires_in": 0}
    left = max(0, int(TTL_SECS - (_now() - float(state.get("at") or 0))))
    return {"session": sid, "present": True,
            "state": {k: v for k, v in state.items() if k != "at"},
            "expires_in": left}


def _longest_fence(text):
    """Longest backtick run, so a selection containing ``` cannot close our fence."""
    best = run = 0
    for ch in text:
        run = run + 1 if ch == "`" else 0
        best = max(best, run)
    return best


def block(sid):
    """The text that rides the next user turn, or '' when there is nothing live."""
    state = get(sid)
    if not state:
        return ""
    head = ("Editor context from the client editor (live state, not a request; the "
            "files on disk are the truth if they disagree):")
    lines = ["- file: `%s`%s" % (
        state["file"],
        (" (%s)" % state["language"]) if state.get("language") else "")]
    if state.get("start_line") or state.get("end_line"):
        lines.append("- lines: %s-%s" % (state.get("start_line") or "?",
                                        state.get("end_line") or "?"))
    if state.get("selection"):
        fence = "`" * max(3, _longest_fence(state["selection"]) + 1)
        lines.append("- selected text:\n%s\n%s\n%s" % (fence, state["selection"], fence))
    if state.get("diagnostics"):
        lines.append("- diagnostics (%d):" % len(state["diagnostics"]))
        for d in state["diagnostics"]:
            lines.append("  - line %s %s%s: %s" % (
                d.get("line") or "?",
                d.get("severity") or "info",
                (" [%s]" % d["source"]) if d.get("source") else "",
                d.get("message") or ""))
    if state.get("reason"):
        lines.append("- client note: %s" % state["reason"])
    return head + "\n" + "\n".join(lines)


def _reset_for_tests():
    with _LOCK:
        _STATE.clear()
