"""Editor context: what the CLIENT editor can see, handed to the next turn.

The one capability a code editor brings that a chat box cannot: the cursor, the
selected text, the language and the diagnostics for the open file. Longrun keeps
ONE slot per session, in memory, with a TTL — it is live state, not a transcript,
so it is never written to the session file and a restart simply empties it.

Every LIMIT lives in `config/editor_context.yaml` (overlaid by the gitignored
`config/editor_context.local.yaml` the WebUI writes, Settings ▸ Harness). It is
re-read on the hot path — mtime-cached, no restart — so the operator tunes the
caps where every other knob lives, never in code.
"""
import os
import threading
import time

from longrun.util import paths

_LOCK = threading.Lock()
_STATE = {}

# Shipped policy + the WebUI overlay (the same split every config file uses).
_PATH = os.path.join(paths.REPO_ROOT, "config", "editor_context.yaml")
_LOCAL_PATH = paths.config_overlay_path(os.path.join(paths.REPO_ROOT, "config"),
                                        "editor_context.local.yaml")

# Safe fallbacks that MATCH the shipped file, so a missing file changes nothing.
_DEFAULTS = {
    "ttl_secs": 900,
    "max_selection_chars": 8000,
    "max_diagnostics": 30,
    "max_file_chars": 400,
    "max_message_chars": 300,
}
# Nothing a client sends may push a bound outside these (a typo in a config file
# must not turn the slot into an unbounded prompt-injection surface).
_BOUNDS = {
    "ttl_secs": (30, 86400),
    "max_selection_chars": (200, 200000),
    "max_diagnostics": (0, 500),
    "max_file_chars": (40, 4000),
    "max_message_chars": (40, 2000),
}

_CACHE = {"key": None, "data": None}
SEVERITIES = ("error", "warning", "info")


def _mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def _read_file(path):
    try:  # 2026-12-13: a lost `.local` heals from its `.bak`, never to defaults.
        from longrun.util.fswrite import restore_bak
        restore_bak(path)
    except Exception:  # noqa: BLE001 — healing must never break the read
        pass
    if not os.path.isfile(path):
        return {}
    try:
        from longrun.util import dataio
        doc = dataio.read_yaml(path) or {}
    except Exception:  # noqa: BLE001 — a broken config file keeps the defaults
        return {}
    return doc if isinstance(doc, dict) else {}


def cfg(reload=False):
    """The LIVE limits: defaults <- shipped file <- WebUI overlay (hot)."""
    key = (_mtime(_PATH), _mtime(_LOCAL_PATH))
    with _LOCK:
        if not reload and _CACHE["key"] == key and _CACHE["data"] is not None:
            return dict(_CACHE["data"])
        data = dict(_DEFAULTS)
        for src in (_read_file(_PATH), _read_file(_LOCAL_PATH)):
            for k in _DEFAULTS:
                if k in src:
                    try:
                        data[k] = int(src[k])
                    except (TypeError, ValueError):
                        pass
        for k, (lo, hi) in _BOUNDS.items():
            data[k] = max(lo, min(hi, int(data[k])))
        _CACHE["key"], _CACHE["data"] = key, dict(data)
    return dict(data)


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
    limits = cfg()
    if not isinstance(payload, dict):
        raise ValueError("body must be an object")
    file = payload.get("file")
    if not isinstance(file, str) or not file.strip():
        raise ValueError("file required")
    file = file.strip()
    if len(file) > limits["max_file_chars"]:
        raise ValueError("file too long")
    language = str(payload.get("language") or "")[:40]
    selection = payload.get("selection")
    selection = selection if isinstance(selection, str) else ""
    if len(selection) > limits["max_selection_chars"]:
        selection = selection[:limits["max_selection_chars"]] + "\n…[truncated]"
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
                "message": str(d.get("message") or "")[:limits["max_message_chars"]],
                "source": str(d.get("source") or "")[:40],
            })
            if len(diags) >= limits["max_diagnostics"]:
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
    # Read the clock and the TTL BEFORE the lock: `cfg()` takes the same lock, and a
    # holder that called it from inside would deadlock the turn.
    ttl, now = cfg()["ttl_secs"], _now()
    with _LOCK:
        state = _STATE.get(sid)
        if state and now - float(state.get("at") or 0) > ttl:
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
    ttl, now = cfg()["ttl_secs"], _now()
    left = max(0, int(ttl - (now - float(state.get("at") or 0))))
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
