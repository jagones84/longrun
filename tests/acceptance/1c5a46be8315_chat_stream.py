#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (chat/todo UI coherence (JAG-274).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""1c5a46be8315 — chat/todo UI coherence (JAG-274).

The chat must read as a CHRONOLOGICAL stream: the newest work is always at the
bottom, a todo step is an inline collapsible section, a sticky "current step"
bar shows what the agent is doing NOW even when the step scrolled up, clicking a
sidebar todo jumps the chat to that step, and a re-plan announcement is drawn
BEFORE the steps it produced (never buried under the list).

Static source assertions (no browser, no server): the WebUI is a single file and
these JS invariants are what we can freeze deterministically. Single-line probes
only (the file may carry CRLF).

Run: python3 tests/1c5a46be8315_chat_stream.py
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

UI = os.path.join(REPO, "webui", "index.html")
SRV = os.path.join(REPO, "src", "longrun", "core/server.py")

html = _read_spa(REPO)
with open(SRV, encoding="utf-8") as f:
    srv = f.read()
with open(os.path.join(REPO, "src", "longrun", "agent/agent.py"), encoding="utf-8") as f:
    srv += f.read()

results = []


def _fn(src, sig):
    i = src.find(sig)
    assert i >= 0, sig
    j = src.find("\nfunction ", i + 1)
    return src[i:j if j > 0 else len(src)]


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def between(text, a, b):
    """Slice text from the first occurrence of `a` to the next occurrence of `b`."""
    i = text.find(a)
    if i < 0:
        return ""
    j = text.find(b, i)
    return text[i:] if j < 0 else text[i:j]


# --- sticky "current step" bar -------------------------------------------------
check("nowbar element exists in the markup", '<div id="nowbar" hidden>' in html)
check("nowbar has its own style", "#nowbar {" in html and "#nowbar .nid" in html)
check("nowbar is a function that prefers the ACTIVE node",
      "function _updateNowBar() {" in html and "_activeNodeId && _nodeById(_activeNodeId)" in html)
check("nowbar hides itself when no step is active", "if (!n) { bar.hidden = true; return; }" in html)
check("nowbar click jumps to the step", 'bar.onclick = () => _scrollToNode(n.id);' in html)
check("the latest activity is stamped on the bar", '_setNowLast("→ " + name);' in html)

# --- open-at-bottom sections ---------------------------------------------------
check("_openSection exists", "function _openSection(nid) {" in html)
# 2026-12-14 SUPERSEDE (operator: no todo grouping in chat — the JAG-274 mover
# and the fresh/open section are gone): the property pinned here is the one
# that survives — the node's id is tracked, and NO chat section is ever
# created, moved or duplicated (there is nothing to duplicate).
check("a node's section is never created/moved/duplicated in the chat",
      "_mkSection" not in _fn(html, "function _openSection(")
      and "_activeScope = null" in _fn(html, "function _openSection(")
      and "if (_next) _root.appendChild(last);" not in html)
check("the section record is still registered for Plan fallback (detached)",
      "_chatNodes[node.id] = det;" in html and "_paintNode(node, det);" in html)
check("_logAppend routes through _openSection",
      "function _logAppend(el, chapter) {" in html and "_openSection(_activeNodeId)" in html)
check("_resetChatTree clears the section map (no session leak)",
      "function _resetChatTree() { _setChatNodes({}); _setChatData(new Map()); _setChatSections({});" in html)
check("done/cancelled/superseded close the section",
      'node.status === "done" || node.status === "cancelled" || node.status === "superseded"' in html)

# --- sidebar todo -> jump the chat to that step --------------------------------
check("_scrollToNode exists and returns a hit", "function _scrollToNode(nid) {" in html
      and "_alignChatNodeTop(log, det);" in between(html, "function _scrollToNode(nid) {", "function _updateNowBar")
      and "return true;" in between(html, "function _scrollToNode(nid) {", "function _updateNowBar"))
_scroll = between(html, "function _scrollToNode(nid) {", "function _updateNowBar")
_align = between(html, "function _alignChatNodeTop(log, det) {", "function _scrollToNode(nid) {")
check("todo click aligns within #log using the live CSS zoom scale",
      "_alignChatNodeTop(log, det);" in _scroll
      and "const scale = _pageScale();" in _align
      and "(detRect.top - scrollportTop) / scale" in _align
      and "log.scrollTo({ top: Math.max(0, nextTop), behavior: \"smooth\" });" in _align)
check("sidebar task click both shows the detail AND jumps",
      "showNodeDetail(n); _scrollToNode(n.id);" in html)
check("the sidebar todo advertises the jump", "click to show details and jump the chat to this step" in html)

# --- chronological stream on reload --------------------------------------------
_lh = between(html, "const _mts = [];", "// Setting `_activeNodeId`")
check("loadHistory builds one ts-ordered stream", "evs.sort((A, B) =>" in _lh)
check("cards/injects fall back to the ts at their `after`", "_tsAt(" in _lh)
check("user turns stay top-level (chronology anchor)",
      'if (m.role === "user") { who("user", m.content, m.ts, m.sender, m.subjob, m.chapter' in html)

# --- re-plan announcement BEFORE the new steps ---------------------------------
_rg = between(html, "async function replanGraph() {", "async function resetPlan()")
check("replanGraph forces a top-level announcement",
      "_setActiveNodeId(null); _setActiveScope(null);" in _rg)
check("the announcement comes BEFORE the drawn steps",
      _rg.find('who("ai", "↻ re-plan') >= 0
      and _rg.find('who("ai", "↻ re-plan') < _rg.find("chatNodeAdd(n)"))
check("a cancelled prompt does nothing", "if (note === null) return;" in _rg)
check("graph.replanned refreshes the panel/feed",
      'es.addEventListener("graph.replanned"' in html)

# --- server side: replan announces on the feed, no chat turn injected ----------
check("server publishes graph.replanned on replan",
      'publish("graph.replanned"' in srv)
_branch = between(srv, 'if action == "replan":', "return {\"added\"")
check("server does NOT inject a chat turn on replan",
      "We deliberately do NOT inject a chat" in srv
      and "_inject(" not in _branch and "push_turn" not in _branch)
check("replan branch only re-plans + publishes the feed event",
      "replan_from_model" in _branch and 'publish("graph.replanned"' in _branch)

# --- JAG-385: the live CoT lives ONLY inline in the chat -----------------------
# It used to be written twice: the inline "chain-of-thought (live)" block AND the
# mobile-only `#cotDrawer` strip at the bottom. On a phone the same monologue
# scrolled in both places. Keep the inline block, drop the drawer entirely.
check("the mobile CoT drawer is gone from the markup", 'id="cotDrawer"' not in html)
check("no cotDrawer/cotFeed plumbing remains",
      "cotDrawer" not in html and "cotFeed" not in html and "cotText" not in html)
check("the live CoT is written inline into the chat block",
      "function ensureThink()" in html
      and "const el = ensureThink();" in html
      and "el.textContent += chunk;" in html)   # RH-26: appended whole, never trimmed

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
