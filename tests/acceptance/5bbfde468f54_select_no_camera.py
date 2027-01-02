#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (cross-panel selection moves NO camera except on explicit take-me-there.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""5bbfde468f54 — cross-panel selection moves NO camera except on explicit take-me-there.

Operator (5bbfde468f54, refined 09c53a1285a2): polls, bridges and node clicks must select
WITHOUT moving any camera; an EXPLICIT navigation — the Sessions rail "focus
agent" menu OR the deck's own A-id click — scrolls both sides into view.

Contract:
  A  focusAgent(sid, scroll) defaults to NO scroll; _applyFocus highlights
     always but scrolls only on the one-shot _scrollNext flag (the 5s poll
     re-render must not yank the table on every cycle);
  B  selectNode(sid, scroll) defaults to NO scroll; scroll only on
     scroll===true (explicit "take me there");
  C  TWO explicit paths travel: focusAgentSession (Sessions rail menu) and
     the deck A-id click; node single/right clicks and onPick stay still;
  D  the bridge forwards the flag (onHighlight passes scroll through).

Deterministic: static source contract, no server, no model, no network.
Run: python3 tests/acceptance/5bbfde468f54_select_no_camera.py
"""
import os
import sys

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


# ---------------- A: row side ----------------------
check("A1 focusAgent takes a scroll flag (default silent)",
      "focusAgent(sid, scroll)" in ORBIT and "const sc = (scroll === true)" in ORBIT)
check("A2 highlight is unconditional, scroll is one-shot",
      'tr.classList.add("rowsel")' in ORBIT and "if (!this._scrollNext) return;" in ORBIT
      and "this._scrollNext = false;" in ORBIT)
check("A3 the poll re-render cannot yank the table (flag consumed)",
      "this._applyFocus();" in ORBIT and "_scrollNext" in ORBIT)

# ---------------- B: organigram side ----------------------
check("B1 selectNode takes a scroll flag (default silent)",
      "selectNode(sid, scroll)" in ORBIT)
check("B2 the node scrolls ONLY on an explicit take-me-there",
      "if (scroll === true && hit)" in ORBIT)
check("B3 the remembered .sel repaint stays scroll-free",
      'x.classList.toggle("sel", x.dataset.sid === this.selSid)' in ORBIT)

# ---------------- C: two explicit paths ----------------------
check("C1 the Sessions-rail menu travels (both sides scroll=true)",
      "this.agents.focusAgent(sid, true)" in ORBIT
      and "this.org.selectNode(sid, true)" in ORBIT)
check("C2 A-id click selects AND travels (explicit take-me-there)",
      "if (tr) this.focusAgent(tr.dataset.sid, true)" in ORBIT)
check("C3 node single click SELECTS only — opening a surface is explicit",
      "this.selectNode(n.dataset.sid);" in ORBIT
      # 2026-11-28 (operator): a single click no longer previews the constellation;
      # it only syncs the selection (onSelect). The menu opens the constellation.
      and "if (this.onSelect) this.onSelect(this.bySid[n.dataset.sid]);" in ORBIT
      and "if (this.onPick) this.onPick(this.bySid[n.dataset.sid]);" not in ORBIT)

# ---------------- D: the flag crosses the bridge ----------------------
check("D1 onHighlight forwards the scroll intent",
      "this.onHighlight(sid, sc)" in ORBIT
      # 2026-11-01: the callback is a block now (it also focuses the constellation), so
      # the pin asserts the wiring and the forwarded flag, not one line of formatting.
      and "this.agents.onHighlight = (sid, scroll) => {" in ORBIT
      and "this.org.selectNode(sid, scroll);" in ORBIT)

print("---")
ok = sum(results)
print("\nv615: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
