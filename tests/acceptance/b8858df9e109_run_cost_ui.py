# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (run-grouped cost panel + Bridge org-table/org-chart UX (JAG-403f).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""b8858df9e109 — run-grouped cost panel + Bridge org-table/org-chart UX (JAG-403f).

Stdlib-only, deterministic, no browser, no model. Covers the three points:

  A) the RH Cost tab groups API calls PER RUN (one user turn); each run is a
     collapsed row with its own total, expandable to the individual calls.
     The ledger now carries an optional `run` id, tagged by `chat_once`.
  B) the Bridge AGENTS table fills its panel with explicit proportional column
     widths, with its new-agent inputs no longer full-width.
  C) the Bridge ORG CHART: single-click = SELECT (highlight the agent in the AGENTS
     table, no panel opens — 2026-11-28), double-click = open the agent's sheet,
     right-click = the quick-action menu (sheet / AGENTS / constellation / prompt),
     which reuses the EXISTING stores/endpoints (no third synced data entry).
"""
import os
import re
import sys
import tempfile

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

tmp = tempfile.mkdtemp(prefix="v404-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(tmp, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(tmp, "graphs")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(tmp, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(tmp, "runs")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(tmp, "costs")
for d in ("cfg", "sessions", "graphs", "edits", "runs", "costs"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if (detail and not ok) else ""))


HTML = _read_spa(REPO)
ORBIT = _read_deck(REPO)
AGENT = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()

# ------------------------------------------------------------------ A) per-run cost
from longrun.model import costs  # noqa: E402

rec1 = costs.record("sess-a", "openrouter:foo", {"prompt_tokens": 10, "completion_tokens": 5}, run="run1")
check("A1 record() persists the run id", rec1 and rec1.get("run") == "run1", str(rec1))
rec2 = costs.record("sess-a", "openrouter:foo", {"prompt_tokens": 3, "completion_tokens": 1}, run="run1")
rec3 = costs.record("sess-a", "openrouter:bar", {"prompt_tokens": 7, "completion_tokens": 2}, run="run2")
rec4 = costs.record("sess-a", "openrouter:foo", {"prompt_tokens": 4, "completion_tokens": 1})
check("A2 record() works without a run id (back-compat)", rec4 and rec4.get("run") is None)
_sum = costs.summary("sess-a", tail=10)
check("A3 summary() exposes run ids in the recent calls",
      [r.get("run") for r in _sum["recent"]] == [None, "run2", "run1", "run1"],
      str([r.get("run") for r in _sum["recent"]]))

check("A4 chat_once tags each call with the turn's run id",
      'run=getattr(trace, "id", None)' in AGENT)

# UI: renderCosts groups by run, collapsed by default, click to expand
check("A5 the Cost panel groups the calls by run",
      "function _costRunHtml(" in HTML and 'class="runrow"' in HTML and 'class="runhd"' in HTML)
check("A6 every run is COLLAPSED by default, click toggles it",
      "let _costOpen = {};" in HTML
      and "_costOpen[h.dataset.k] = !_costOpen[h.dataset.k]" in HTML)
check("A7 calls without a run id fold into ONE bucket (no row flood)",
      'r.run || "~norun"' in HTML and 'g.key === "~norun"' in HTML)
check("A8 the expanded run lists the individual calls (.runbody)",
      'class="runbody"' in HTML and "_costCallsHtml(" in HTML and ".runbody .costrow" in HTML)
# b34eb2491b9b: the operator asked for ONE line per run — the money and the counts are
# `flex: none` so clipping the model name never hides a value; the full model text
# now lives in the row tooltip (`title="expand this run · <models>"`).
check("A9 a collapsed run row is ONE line (no wrap at narrow rail width)",
      ".runhd { display: flex; flex-wrap: nowrap;" in HTML)
# 2027-01-02 (operator: "wrapped model unacceptable … one line only per ledger"):
# a call row is ONE line too — no wrap, the model ellipsises, optional facts drop
# out in a narrow rail, and the full text lives in the row tooltip.
check("A10 expanded cost-call rows are ONE line (no wrap at narrow rail width)",
      ".costrow { display: flex; flex-wrap: nowrap;" in HTML
      and "@container (max-width: 430px) { .costrow .opt { display: none; } }" in HTML)
check("A11 the model label ellipsises and the full text stays in the tooltip",
      ".runhd .rm { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" in HTML
      and "this run \\u00b7 ' + _attr(mtxt)" in HTML)
check("A12 the call-row model label ellipsises and the full text stays in the tooltip",
      ".costrow .cm { flex: 1 1 0; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" in HTML
      and '<div class="costrow" title="\' + _attr(full)' in HTML)

# ------------------------------------------------------------------ B) AGENTS table
check("B1 the agents table fills its panel without a dead right gap",
      "table.at{width:100%;table-layout:fixed" in ORBIT)
check("B2 the table declares explicit proportional column widths",
      '<col class="c-id">' in ORBIT and '<col class="c-model">' in ORBIT
      # JAG-2.8 restyled the board; the CONTRACT is that every column width is
      # declared explicitly (a magic number in the test only froze the old skin).
      # a2214b96efd4: the table has FOUR columns — ID, Agent (no width: it takes the rest),
      # Model (fitted to its own refs) and the ⋮ action gutter.
      and all(("table.at col.c-%s{width:" % _c) in ORBIT
              for _c in ("id", "model", "act")))
check("B3 the new-agent inputs are no longer full-width",
      # 7ae0eea9ae0f (accessibility) put an aria-label on the same tag, so pin the ELEMENT's
      # contract (its placeholder + its fixed width), not one attribute order.
      bool(re.search(r'<input\b[^>]*\bid="agNewName"[^>]*\bplaceholder="new agent — name…"'
                     r'[^>]*\bstyle="width:240px;flex:none"', ORBIT)))

# ------------------------------------------------------------------ C) org chart
check("C1 a single click SELECTS + focuses the agent; the constellation opens from the menu",
      # 2026-11-28 (operator): a single click must not open the constellation view.
      # It only syncs the selection (onSelect); the right-click menu's Constellation
      # item is what runs onPick (tac.open + applyView in a hosted frame).
      "if (this.onSelect) this.onSelect(this.bySid[n.dataset.sid]);" in ORBIT
      and "if (this.onPick) this.onPick(this.bySid[n.dataset.sid]);" not in ORBIT
      and re.search(r'\(a\) => \{\s*this\.tac\.open\(a, "agent"\);', ORBIT) is not None)
check("C2 double-click still opens the agent's session in the main app",
      # 2026-11-29 (operator): in the hosted ORG float panel a single click opens the
      # session too (onOpen, keepPanel=true), so the sheet-open gesture is now guarded
      # by `!this.one`; `gotoAgent` gained a `keepPanel` argument. The CONTRACT is
      # unchanged — a double-click routes the node's sid to `onGoTo` and `gotoAgent`
      # navigates the deck — so pin that, not the old exact line skin.
      re.search(r"n\.ondblclick = \(\) => \{ if \(!this\.one && this\.onGoTo\) "
                r"this\.onGoTo\(this\.bySid\[n\.dataset\.sid\]\); \};", ORBIT) is not None
      and re.search(r"gotoAgent\(agent(?:, keepPanel)?\)\{ if \(!agent\) return; "
                    r"this\._deckGo\(agent\.session", ORBIT) is not None)
check("C3 right-click opens a quick-action menu on the node",
      "n.oncontextmenu = (ev) =>" in ORBIT and 'm.className = "ctxmenu"' in ORBIT)
check("C3b the menu is built + torn down safely",
      "closeMenu(){" in ORBIT and 'm.className = "ctxmenu"' in ORBIT)
check("C4 the menu REUSES existing stores/endpoints (no new data entry)",
      "this.togglePrompt(a.session);" in ORBIT and "openPrompt(a){" in ORBIT
      and "clearOrbitSession(a.session);" in ORBIT)
check("C5 the org-chart header documents the three gestures",
      "click = select" in ORBIT and "dbl-click = open" in ORBIT and "right-click = actions" in ORBIT)

print("---")
ok = sum(results)
print("%d/%d checks passed" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
