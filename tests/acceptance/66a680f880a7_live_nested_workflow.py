#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the live chat nests the turn's work under its todo, exactly like a reload.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""66a680f880a7 — the live chat nests the turn's work under its todo, exactly like a reload.

Operator: *"the chat session is not refreshed realtime … i don't see the chat
workflow under the todo/justifications, i see it only if i press the refresh
button — but that button causes a temporary blackout of the chat."*

Every card/inject is PERSISTED with the step it belongs to (`node=_cur_node()`,
the same value `persist_tool_card` / `persist_inject` store), so a RELOAD nests
the work under that todo. The LIVE render events carried no node, so the stream
piled the work into the free group ABOVE the todo cards; and a completed step's
section was collapsed live while loadHistory reopens every step that holds work.
Hence: nothing under the todos until ↻.

This pins both halves of the fix:

  A) the chat loop stamps the SAME step on the live render events (and never on
     a transient frame a reload cannot reproduce);
  B) the WebUI points the next card/inject at that step, opens the step the work
     landed in, and never hides a completed step that holds cards.

Deterministic: reads the two sources; no server, no model, no network.
Run: python3 tests/acceptance/66a680f880a7_live_nested_workflow.py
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


UI = _read_spa(REPO)
with open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8") as f:
    AGENT = f.read()

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    """Record one deterministic live-nesting contract."""
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def _body(source: str, name: str, next_name: str) -> str:
    """Return a named block of source up to the next occurrence of `next_name`."""
    start = source.find(name)
    end = source.find(next_name, start + len(name))
    return source[start:end] if start >= 0 and end > start else ""


def _call_order_ok(ui: str) -> bool:
    """The tool.call handler places before it paints: `_atNode` precedes the
    `toolCard` call inside the SAME listener (a narration row may sit between —
    it appends under the same stamped step)."""
    seg = _body(ui, 'es.addEventListener("tool.call"',
                'es.addEventListener("tool.result"')
    a, b = seg.find("_atNode(d.node)"), seg.find("toolCard(d.tool, d.args)")
    return 0 <= a < b


# --- A: the chat loop stamps the live render events --------------------------
_loop = AGENT[AGENT.find("def _cur_node():"):AGENT.find("def _after():")]
check("A1 the live emitter is wrapped ONCE, from the same _cur_node() a reload uses",
      "_live_on_event = on_event" in _loop
      and "def on_event(kind, **d):" in _loop
      and "_nid = _cur_node()" in _loop
      and 'd["node"] = _nid' in _loop)
check("A2 every persisted card/inject kind is stamped",
      all(('"%s"' % k) in _loop for k in
          ("tool.call", "tool.result", "tool.blocked", "harness.inject")))
check("A3 transient frames are NOT stamped (a reload cannot reproduce them)",
      'd.get("inject_kind") == "system"' in _loop
      and 'd.get("repeat")' in _loop
      and 'd.get("tool") == "todo.write"' in _loop)
check("A4 the persisted writers keep using the SAME _cur_node() (one truth)",
      AGENT.count("node=_cur_node()") >= 5
      and 'persist_inject(sess, kind, wire["content"], node=_cur_node()' in AGENT)

# --- B: the WebUI honours that node -----------------------------------------
_at = _body(UI, "function _atNode(nid) {", "function _openSection(nid) {")
check("B1 _atNode points the next append at the stamped step",
      "_activeNodeId = nid" in _at and "_activeScope = null" in _at)
check("B2 a live tool card is placed under its step",
      # 2026-12-13: the tool.call handler paints the model's narration row
      # (`who("ai", d.say)`) between the placement and the card — the exact
      # one-liner is gone, but the ORDER is the contract: _atNode first, then
      # the card (both append under the stamped step).
      _call_order_ok(UI))
check("B3 a live harness inject is placed under its step",
      "_atNode(d.node); harnessInject(d)" in UI)
_open = _body(UI, "function _openSection(nid) {", "function _logAppend(el, chapter)")
# 2026-12-14 SUPERSEDE (operator: no todo grouping in chat): there is no step
# section to open — work under a step is visible live by construction because
# it appends straight to the turn/batch (no hidden wrapper).
check("B4 work under a step is visible live (no wrapper, straight to the turn)",
      "_activeNodeId = nid" in _open and "_activeScope = null" in _open
      and "_updateNowBar()" in _open)
_upd = _body(UI, "function chatNodeUpdate(node) {", "function _repaintChatNodes()")
check("B5 a completed step with cards is never collapsed (a reload reopens it)",
      "kids.children.length" in _upd
      and "if (!kids || !kids.children.length) d.open = false;" in _upd)
_apply = _body(UI, "function applyGraphEvent(d) {", "function planNodes(g)")
check("B6 the SESSION is the boundary — an event without a run is not dropped",
      "if (!d || !d.node) return;" in _apply
      and "!d.run" not in _apply)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
