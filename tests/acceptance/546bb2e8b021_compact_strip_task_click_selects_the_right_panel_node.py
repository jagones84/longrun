#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (compact strip task click selects the right panel node) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""546bb2e8b021 — compact strip task click selects the right panel node

MEASURED (operator, 2026-12-14, Chrome DevTools against the live server): clicking a
task row in the compact task strip (the "todo overview" box, `#csBody` -> `renderTaskList`
rows wired at `webui/assets/app/13-plan-goal.js:792` -> `_taskGo`) changed NOTHING in the
right-hand Plan/todo panel, while clicking the SAME task's own RH row (`#tasks .task`,
`:947-953`) selected it (detail box filled, row flashed). The worst case is a
done/cancelled/superseded step that the transcript never referenced: it has no
`details.tctree` section, so `_taskGo` fell straight to the generic `focusInsp("plan")`
(`:813`) and the panel stayed on whatever it showed before.

ROOT CAUSE: `_taskGo` only flashed+scrolled `#log details.tctree` and otherwise called
the GENERIC `focusInsp("plan")`. It never drove the node-selection path the RH row uses
(`showNodeDetail` + `_lastPlanNode`), so the two surfaces that must be ONE object
(webui.md rule 4) diverged.

FIX PINNED HERE (all static, offline — no browser, server or network):
  A `_taskGo` drives the SAME selection path as the RH row: it calls `_focusPlanNode`
    (the ONE helper already used by the deep-link and postMessage entries) — never a
    second implementation of the selection;
  B the existing transcript behaviour is KEPT (flash + scroll the `details.tctree`
    section when present), not dropped;
  C a node with no RH row (plan deleted, or an unreferenced past step) still produces
    an EXPLICIT, visible outcome — never a silent no-op (webui.md rule 1/6):
    the node's own detail from the chat registry, else a visible `role="status"` notice;
  D the RH selection state `_focusPlanNode` sets is the shared one (`showNodeDetail`
    fills `#taskDetail` and records `_lastPlanNode`; the row gets `.fresh`).

Run: python3 tests/acceptance/546bb2e8b021_compact_strip_task_click_selects_the_right_panel_node.py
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


go = _body(UI, "function _taskGo(id)", "function _taskNotSelectable")
not_sel = _body(UI, "function _taskNotSelectable(id)", "function renderGraph")
focus = _body(UI, "function _focusPlanNode(nid)", "function showNodeDetail")
show_detail = _body(UI, "function showNodeDetail(n)", "async function _showJobThread")
strip_row = _body(UI, "b.onclick = () => _taskGo(n.id)", "b.oncontextmenu")

# --- A: the strip click drives the SAME selection path as the RH row -----------------
check("A1 the strip row click still calls _taskGo(n.id)",
      "_taskGo(n.id)" in strip_row)
check("A2 _taskGo drives the RH selection through the SHARED helper _focusPlanNode",
      "_focusPlanNode(id)" in go)
check("A3 that helper is the SAME one the RH/deep-link paths use",
      "_focusPlanNode(_dn)" in UI          # 10-session-actions.js deep link
      and "_focusPlanNode(d.node)" in UI)  # 23-layout-boot.js postMessage path
check("A4 no second selection implementation: _taskGo does not re-call showNodeDetail "
      "for the selectable path",
      "showNodeDetail(" not in go)

# --- B: the transcript behaviour is kept, not dropped --------------------------------
check("B1 _taskGo still finds the step's transcript section",
      'details.tctree[data-id="' in go)
check("B2 _taskGo still flashes it (.tctree-flash)",
      "tctree-flash" in go and "classList.add(\"tctree-flash\")" in go)
check("B3 _taskGo still scrolls it into view",
      "scrollIntoView" in go)
check("B4 _taskGo no longer stops early once the transcript section exists",
      "return;" in go and go.index("tctree-flash") < go.index("_focusPlanNode(id)"))

# --- C: a non-selectable node still produces an explicit, visible outcome ------------
check("C1 _taskGo routes the no-row case to _taskNotSelectable",
      "if (!row) _taskNotSelectable(id)" in go)
check("C2 _taskGo checks the RH row by id (the same selector the selection fills)",
      '#tasks .task[data-id="' in go)
check("C3 _taskNotSelectable falls back to the chat registry node detail",
      "_chatData.get(String(id))" in not_sel and "showNodeDetail(node)" in not_sel)
check("C4 otherwise it writes a VISIBLE notice (role=status), never a silent return",
      'role="status"' in not_sel and "not in the plan panel" in not_sel)
check("C5 the notice is rendered, not only declared (innerHTML into a real box)",
      "box.innerHTML" in not_sel)
check("C6 the Plan inspector section is opened so the outcome is SEEN",
      'focusInsp("plan")' in not_sel)

# --- D: the shared selection state reached is the one the RH row sets ----------------
check("D1 showNodeDetail records the selection (_lastPlanNode) and fills #taskDetail",
      "_lastPlanNode = n.id" in show_detail and '$("taskDetail").innerHTML' in show_detail)
check("D2 _focusPlanNode calls showNodeDetail on the resolved node",
      "showNodeDetail(n)" in focus)
check("D3 _focusPlanNode flashes the selected RH row (.fresh) — the visible state",
      'classList.add("fresh")' in focus)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
