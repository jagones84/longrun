#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (plan panel and compact strip fall back to the current chat's todo nodes when the session stored) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""19a84c8f9f41 — plan panel and compact strip fall back to the current chat's todo nodes when the session stored graph is empty

MEASURED (operator, 2026-12-14, Chrome DevTools against the live server): session
`telegram` displayed `<details class="tctree" data-id="n1|n2|n3">` todo groups in the
transcript, yet the right-hand Plan panel's `#taskCount` was empty and the composer
strip's `#csBody` read exactly "no tasks in this session yet" — while
`GET /api/sessions/telegram/graph` returned 0 nodes (that session's graph file was
cleared). A direct probe (`applyGraphEvent({session:'telegram', node:{id:'ZT1',...}})`)
left BOTH surfaces unchanged, proving the accepted node frame was discarded.

ROOT CAUSE: both surfaces read ONLY the module-level `graph` object, which `loadPlan()`
maps to `null` whenever the session has no nodes; and `_applyGraphPanelEvent` DROPS the
incoming node (`if (!graph) { loadGraph(); return; }`) — `loadGraph()` -> `loadPlan()`
always resolves to `graph = null`, so every frame was thrown away. The transcript, by
contrast, paints its todo groups from the same frames through `chatNodeAdd/Update`.

CONTRACT PINNED HERE (all static, offline — no browser, server or network):
  A the transcript REGISTERS the node data it paints (`_chatData`, id -> node, in chat
    order), fed by `_paintNode`, cleared with the rest of the chat tree, and exported;
  B the chain `applyGraphEvent -> _applyChatGraphEvent -> chatNodeAdd -> _mkSection ->
    _paintNode` really reaches that registry — so an accepted frame is not lost;
  C the RH Plan panel (`renderGraph`) consults the chat nodes ONLY AFTER the stored graph
    and its latest-non-empty-plan fallback are both empty;
  D the compact strip (`renderTaskList`) does the same, after its JAG-640 fallback;
  E the fallback renderer sets `#taskCount` and calls `_csLabel()`, so the "N/M tasks
    Completed" strip label agrees with what the transcript shows;
  F the empty-graph branch of `_applyGraphPanelEvent` still reaches `renderGraph()`.

Run: python3 tests/acceptance/19a84c8f9f41_plan_panel_and_compact_strip_fall_back_to_the_current_chat_s_todo_nodes_when_the_session_stored_graph_is_empty.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string.

    The asset list is parsed from index.html itself (the <link> stylesheet and the
    ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags so the
    text mirrors the pre-split inline layout."""
    with io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


UI = _read_spa(REPO)
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _body(source, name, next_name):
    """Return a named function and its body from the inline UI script."""
    start = source.find(name)
    end = source.find(next_name, start + len(name))
    return source[start:end] if start >= 0 and end > start else ""


paint_node = _body(UI, "function _paintNode(node, det)", "function _mkSection")
mk_section = _body(UI, "function _mkSection(node)", "function chatNodeAdd")
chat_node_add = _body(UI, "function chatNodeAdd(node)", "function chatNodeUpdate")
chat_node_update = _body(UI, "function chatNodeUpdate(node)", "function _repaintChatNodes")
reset_tree = _body(UI, "function _resetChatTree()", "function _nodeDepth")
chat_apply = _body(UI, "function _applyChatGraphEvent(d)", "function _applyGraphPanelEvent")
panel_apply = _body(UI, "function _applyGraphPanelEvent(d)", "function applyGraphEvent")
apply_event = _body(UI, "function applyGraphEvent(d)", "function planNodes")
chat_nodes = _body(UI, "function _chatPlanNodes()", "function _renderChatGraph")
render_chat = _body(UI, "function _renderChatGraph(box, nodes)", "function renderTaskList(host)")
render_graph = _body(UI, "function renderGraph()", "async function dropPlan")
render_task_list = _body(UI, "function renderTaskList(host)", "function _taskGo")

# --- A: the registry exists, is fed by the paint path, cleared and exported -----------
check("A1 the chat-node DATA registry exists (id -> node, chat order)",
      "let _chatData = new Map();" in UI)
check("A2 _chatData is fed by the transcript's paint funnels",
      "_chatData.set(node.id, node)" in paint_node)
check("A3 _mkSection reaches the paint funnel",
      "_paintNode(node, det)" in mk_section)
check("A4 the chat tree reset clears the registry too",
      "_setChatNodes({})" in reset_tree and "_setChatData(new Map())" in reset_tree)
check("A5 _chatData is exported (module export list)",
      re.search(r"export \{ _chatNodes, _chatData,", UI) is not None)
check("A6 the cross-module setter is exported",
      re.search(r"_setChatNodes, _setChatData,", UI) is not None)

# --- B: an accepted node frame really reaches the registry ---------------------------
check("B1 applyGraphEvent routes a same-session node into the chat paint path",
      "_applyChatGraphEvent(d)" in apply_event and "_applyGraphPanelEvent(d)" in apply_event)
check("B2 _applyChatGraphEvent adds/updates the chat section",
      "chatNodeAdd(d.node)" in chat_apply and "chatNodeUpdate(d.node)" in chat_apply)
check("B3 chatNodeAdd creates the section via _mkSection (which paints + registers)",
      "_mkSection(node)" in chat_node_add)
check("B4 chatNodeUpdate repaints through _paintNode (which registers)",
      "_paintNode(node, det)" in chat_node_update)

# --- C: the RH Plan panel consults the chat nodes as the LAST fallback ---------------
check("C1 renderGraph reads the chat's nodes",
      "_chatPlanNodes()" in render_graph)
check("C2 renderGraph renders the chat fallback in the empty-graph branch",
      "if (_chat.length) { _renderChatGraph(box, _chat); return; }" in render_graph)
check("C3 renderGraph renders the chat fallback AFTER the stored-plan fallback",
      "showing historical plan" in render_graph
      and "_renderChatGraph(box, _chat)" in render_graph
      and render_graph.index("showing historical plan")
      < render_graph.rindex("_renderChatGraph(box, _chat)"))

# --- D: the compact strip consults the chat nodes after its stored-plan fallback ------
check("D1 renderTaskList reads the chat's nodes",
      "_chatPlanNodes()" in render_task_list)
check("D2 renderTaskList consults the chat nodes AFTER the stored-plan fallback",
      "showing historical plan" in render_task_list
      and "_chatPlanNodes()" in render_task_list
      and render_task_list.index("showing historical plan")
      < render_task_list.index("_chatPlanNodes()"))
check("D3 the strip labels the chat fallback honestly",
      "this chat is displaying" in render_task_list)

# --- E: the fallback renderer makes the strip label and counts agree -----------------
check("E1 the chat fallback sets the done/total count",
      '$("taskCount").textContent' in render_chat)
check("E2 the chat fallback repaints the strip label (_csLabel)",
      "_csLabel()" in render_chat)
check("E3 the chat fallback renders the RH task rows from the chat nodes",
      "taskTree(nodes)" in render_chat)

# --- F: the empty-graph frame is no longer dropped from the panel's point of view ----
check("F1 _applyGraphPanelEvent's empty-graph branch still triggers a render",
      "loadGraph()" in panel_apply and "renderGraph()" in panel_apply)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
