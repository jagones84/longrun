#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (graph events received during history replay do not duplicate chat todos.""") — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""3133bc38f0fe — graph events received during history replay do not duplicate chat todos."""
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


UI = _read_spa(REPO)

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    """Record one deterministic live-render contract."""
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def _function_body(source: str, name: str, next_name: str) -> str:
    """Return a named function and its body from the inline UI script."""
    start = source.find(name)
    end = source.find(next_name, start + len(name))
    return source[start:end] if start >= 0 and end > start else ""


queue = _function_body(UI, "function _queueHistoryGraphEvent", "function _flushHistoryGraphEvents")
flush = _function_body(UI, "function _flushHistoryGraphEvents", "function applyGraphEvent")
apply = _function_body(UI, "function applyGraphEvent(d)", "function planNodes")
chat_apply = _function_body(UI, "function _applyChatGraphEvent(d)", "function _applyGraphPanelEvent")
panel_apply = _function_body(UI, "function _applyGraphPanelEvent(d)", "function applyGraphEvent")
history = _function_body(UI, "async function loadHistory()", "/* v1.6.3 (JAG-55): splits")

check("same-session graph events defer chat DOM updates during history replay",
      "_historyReplaySession === sessionId" in apply
      and "_queueHistoryGraphEvent(d)" in apply
      and "_applyChatGraphEvent(d)" in apply
      and apply.index("_queueHistoryGraphEvent(d)") < apply.index("_applyChatGraphEvent(d)"))
check("replay queue coalesces feed and chat events by session and node ID",
      "new Map()" in UI
      and "d.session" in queue
      and "d.node.id" in queue
      and ".set(" in queue)
check("queued node events flush only after replay releases ownership",
      "_setHistoryReplaySession(null)" in history
      and "_flushHistoryGraphEvents(_historySid)" in history
      and history.index("_setHistoryReplaySession(null)")
      < history.index("_flushHistoryGraphEvents(_historySid)"))
check("flush reuses the normal session-filtered, ID-upsert event path",
      "applyGraphEvent(event)" in flush
      and "_chatNodes[d.node.id]" in chat_apply
      and "chatNodeUpdate(d.node)" in chat_apply
      and "d.session !== sessionId" in apply)
check("newer graph state replaces older queued state for the same node",
      "_historyGraphPending.set(key, Object.assign({}, d, {session: sid}))" in queue)
check("the right-hand task graph remains live while chat replay defers rows",
      "_applyGraphPanelEvent(d)" in apply
      and "renderGraph()" in panel_apply)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
