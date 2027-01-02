#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (per-session chat state and instant history replay (JAG-455/JAG-458).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""d4de18c50ebc — per-session chat state and instant history replay (JAG-455/JAG-458).

Pins the WebUI's local-only todo disclosure and chat viewport lifecycle. Guards
against animated autoscrolling once per historical item. Deterministic source
checks only: no browser, server, model, network, or batch UI driver.
"""
import os
import sys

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

html = _read_spa(REPO)

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


# The expanded todo ids are browser presentation state, namespaced by session.
check("1a todo expansion has its own localStorage key",
      'const _todoOpenStorageKey = "sf_tctree_open";' in html)
check("1b open todo ids are saved under the owning session id",
      'map[sid] = [...new Set(ids.map(String))];' in html
      and 'localStorage.setItem(_todoOpenStorageKey' in html)
check("1c restored disclosure state is applied to chat todo sections",
      'function _restoreTodoOpenState(sid)' in html
      and 'querySelectorAll("details.tctree")' in html
      and '_restoreTodoOpenState(_historySid)' in html)
check("1d manual disclosure changes capture that session's open todo ids",
      'document.addEventListener("toggle"' in html
      # 2026-12-14 (operator: TRAE-style sequential batches): the disclosure
      # selector now also covers the new `details.seqgroup` fold — same rule
      # (a manual open/close is captured), one more fold kind.
      and 'e.target.matches("details.tctree, details.tgroup, details.seqgroup")' in html
      and '_saveTodoOpenState(sessionId, open)' in html)

# Deleted and cleared sessions must not leave stale local UI state. The session
# list is also authoritative for garbage collection if an SSE event was missed.
check("2a session deletion removes its saved disclosure state",
      '_forgetTodoOpenState(d.session)' in html)
check("2b clearing a session removes its old todo disclosure state",
      'if (d.session) _forgetTodoOpenState(d.session);' in html)
check("2c stale entries are pruned only from a valid sessions response",
      'Array.isArray(out.sessions)' in html
      and '_pruneTodoOpenState(out.sessions)' in html)

# History reconstruction should not smoothly scroll for every replayed item.
check("3a scrolling is suppressed for the session being replayed",
      '_historyReplaySession === sessionId' in html)
# 2026-12-08: `_jumpLogToBottom` now takes a completion callback and RE-PINS while the
# container is short — `content-visibility: auto` turns an off-screen group's height into an
# estimate, so one write landed ~730 px above the newest message and switched stick OFF.
check("3b the completed replay jumps to the bottom with smooth scrolling disabled",
      'function _jumpLogToBottom(done)' in html
      and 'log.style.scrollBehavior = "auto"' in html
      and '_jumpLogToBottom((ok) => { if (ok !== false) _setStick(true); })' in html)
check("3c replay restoration is finalized after the historical DOM is built",
      '_historyReplaySession = null;' in html
      and 'if (!_restoreChatScrollState(_historySid)) {' in html)
check("3d compaction/system summaries replay as a labelled card, never an AI bubble",
      'if (m.role === "system")' in html and 't: "s", v: m' in html
      and 'inject_kind: "compacted history"' in html
      and 'typeof e.v.ts === "number" ? e.v.ts : null' in html)

# Chat viewport position is independent for each session and survives replay.
check("4a chat viewport has its own per-session localStorage key",
      'const _chatScrollStorageKey = "sf_chat_scroll";' in html)
check("4b scroll positions are saved under their session id",
      'map[sid] = Math.max(0, Number(scrollTop) || 0);' in html
      and 'localStorage.setItem(_chatScrollStorageKey' in html)
check("4c user scrolling saves position but history replay does not overwrite it",
      'addEventListener("scroll"' in html
      and '_historyReplaySession !== sessionId' in html
      and '_saveChatScrollState(sessionId, log.scrollTop)' in html)
_sel = html[html.find('function selectSession(s)'):]
_outgoing_save = _sel.find('_saveChatScrollState(sessionId,')
_session_change = _sel.find('setSessionId(s.id); localStorage.setItem("sf_session", sessionId);')
check("4d switching sessions saves outgoing viewport before changing session id",
      # 2026-12-13: the save expression gained a null-guard (`const _log =
      # $("log"); if (_log) …`, Dec-10 — a missing #log used to abort the
      # whole switch). The contract is the ORDER inside selectSession: the
      # outgoing scroll is saved BEFORE the session id changes.
      'function selectSession(s)' in html and _outgoing_save >= 0
      and _session_change >= 0 and _outgoing_save < _session_change)
check("4e history restores saved viewport and jumps to bottom only without saved state",
      'function _restoreChatScrollState(sid)' in html
      and 'if (!_restoreChatScrollState(_historySid)) {' in html
      and '_setStick(_nearBottom());' in html)
check("4f deleted sessions lose their saved viewport state",
      '_forgetChatScrollState(d.session)' in html)
check("4g clearing and stale-session cleanup remove saved viewport state",
      'session.cleared' in html and '_forgetChatScrollState(d.session)' in html
      and '_pruneChatScrollState(out.sessions)' in html)

print("---")
okc = sum(results)
print("\nv456: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
