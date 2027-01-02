#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Control team headers drag (Sessions sidebar parity) + A1 fix.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""f3f81935554b — Control team headers drag (Sessions sidebar parity) + A1 fix.

  A  the group header shows a grip and grabs (same affordance as rows).
  B  headers bind the shared DragSort engine as tr.grp-head items with a
     team-only commit path (kind=team, stray/__none__ never persisted).
  C  groups render in the shared stored team order (no second truth).
  D  header tail clicks die after a drag (no accidental toggle).

Deterministic: static source contract, no server, no model, no network.
Run: python3 tests/acceptance/f3f81935554b_team_header_drag.py
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


check("A1 header carries a team grip with grab cursors",
      'title="drag to reorder this team"' in ORBIT
      and "tr.grp-head .grp-h{" in ORBIT and "cursor:grab" in ORBIT)
check("A2 header drag states visible",
      "tr.grp-head.dragging" in ORBIT and "tr.grp-head.drop-before" in ORBIT)
check("B1 headers bind DragSort as grp-head items",
      'itemSel: "tr.grp-head"' in ORBIT and 'idKey: "grp"' in ORBIT)
check("B2 team moves persist kind=team, stray buckets filtered",
      '_persistTeamOrder' in ORBIT and '{kind: "team", ids' in ORBIT
      and "teamsOnly" in ORBIT)
check("C1 groups render in the shared stored team order",
      # projmenu-groupsort: manual mode keeps the stored drag order, any other key
      # reorders through the SHARED FilterSort.groupCmp — the order call grew a
      # mode flag, so pin the stable parts, not the exact argument list.
      "this._teamBase = groups.map(g => g.id)" in ORBIT
      and "DragSort.orderByIds(groups," in ORBIT and "this._order.teams || []" in ORBIT
      and "teams: d.teams || []" in ORBIT)
check("D1 header tail click swallowed after a drag",
      "h.onclick = toggleGroup" in ORBIT
      and "DragSort.consumeClick(ev)) return" in ORBIT)
check("E1 view splitters live inside their row, between the two panels",
      'row.insertBefore(sp, B)' in ORBIT
      and 'sp.className = "rz-vcol"' in ORBIT)

print("---")
ok = sum(results)
print("\nv625: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
