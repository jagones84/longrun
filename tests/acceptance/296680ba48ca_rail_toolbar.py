#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the rail top is ONE tight toolbar; self-explanatory prose is gone.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""296680ba48ca — the rail top is ONE tight toolbar; self-explanatory prose is gone.

Operator report (screenshot of the LH panel): the permanent "new session title"
input, the permanent search input, the activity bar and "hide empty" stacked to
~120px of dead vertical space; and several panels carried long explanatory
sentences that say what the UI already says.

Contract:
  A) the rail top is a single toolbar row: ＋ (opens the new-session DIALOG),
     🔍 (opens the search row on demand, Esc clears + closes), the
     running/finished chip, and hide-empty — nothing permanent above the list.
  B) the obvious prose is gone (short, factual lines only where semantics are
     NOT self-evident: exit-code hooks, backup path).

Run: python tests/acceptance/296680ba48ca_rail_toolbar.py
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

TMP = tempfile.mkdtemp(prefix="v631_")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPHS_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(TMP, "threads")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "threads", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


UI = _read_spa(REPO)
ORBIT = _read_deck(REPO)


def block(selector, text=None):
    doc = text if text is not None else UI
    head = selector + " {"
    if head not in doc:
        return ""
    return doc.split(head)[1].split("}")[0]


# ---- A. one toolbar row --------------------------------------------------------
check("A1 the rail top is ONE toolbar row (no permanent input stack)",
      'class="rail-tools" role="toolbar"' in UI and "rail-workspace" not in UI)
check("A2 the toolbar holds ＋ · 🔍 · activity · hide-empty in that order",
      UI.index('id="railNew"') < UI.index('id="railSearch"')
      < UI.index('id="runsBar"') < UI.index('id="hide-empty"'))
check("A3 ＋ opens the new-session dialog (name asked there, not in the rail)",
      'id="railNew" data-call="newSession"' in UI
      and 'id="nsTitle"' in UI and 'id="sessInp"' not in UI)
check("A4 the magnifier opens the search row ON DEMAND (hidden by default)",
      'id="railSearch"' in UI and 'aria-controls="railSearchRow"' in UI
      and '<div id="railSearchRow" class="rail-search" hidden>' in UI
      and 'row.hidden = !open;' in UI)
check("A5 Esc closes the search row and clears the filter",
      'if (e.key !== "Escape") return;' in UI
      and "if (inp.value) { inp.value = \"\"; loadSessions(); }" in UI)
check("A6 the running/finished chip is still there (with its counts)",
      'id="runsBarRun"' in UI and 'id="runsBarDone"' in UI
      and 'id="runsPanel"' in UI and "position: fixed" in block(".runs-panel"))
# f853eef9ef04: the funnel became the SHARED filter+sort control (the same panel as the
# Control AGENTS table). It now opens that panel instead of toggling the checkbox
# directly; #hide-empty stays the rail's effective hide-empty value and the
# pressed state still reads as a filled funnel.
# 7ae0eea9ae0f (accessibility): the same input gained an aria-label, so the pin matches the
# ELEMENT and asserts it is a hidden checkbox — a naming pass is not a lost control.
_HIDE_EMPTY = re.search(r'<input\b[^>]*\bid="hide-empty"[^>]*>', UI)
_HIDE_EMPTY_TAG = _HIDE_EMPTY.group(0) if _HIDE_EMPTY else ""
check("A7 the funnel is the shared filter+sort control (state visible)",
      'id="hideEmptyBtn" aria-pressed="false"' in UI
      and 'type="checkbox"' in _HIDE_EMPTY_TAG
      and re.search(r"(?:^|\s)hidden(?:\s|/?>|$)", _HIDE_EMPTY_TAG)
      and 'aria-pressed="true"] svg path { fill: currentColor; }' in UI
      and 'FilterSort.mount({' in UI
      and 'cb.checked = !!st.hideEmpty;' in UI)
check("A8 the revealed list re-closes the search row when it clears the filter",
      'const row = $("railSearchRow"); if (row) row.hidden = true;' in UI)
# 2026-12-31 (operator, squeezed rail: *"alcuni comandi non entrano se squeezed"* — the
# screenshot cut `teams proj…` off at the panel edge). Every item but the runs bar is
# `flex: 0 0 auto`, so the old nowrap row overflowed the 220px default rail and the
# `aside`'s `overflow: hidden` CLIPPED the last controls — a command you cannot reach.
# The toolbar now wraps its second line like the rail HEAD does (2026-11-17).
check("A9 the toolbar WRAPS, so a squeezed rail never clips a command",
      "flex-wrap: wrap" in block("aside .rail-tools"))

# ---- B. prose that only repeated the UI ---------------------------------------
GONE = [
    "Full prompt stack for this session",
    "read-only references — edit them in Settings",
    "The summarizer reads the full old transcript in bounded parts",
    "Use the structured forms above (and the dedicated panels",
    "They do not call an LLM or test remote credentials",
    "The team = the assignee plus its direct reports",
]
check("B1 every self-explanatory paragraph is gone", all(g not in UI and g not in ORBIT for g in GONE),
      [g for g in GONE if g in UI or g in ORBIT])
# 2026-11-07: the diagnostics card now names BOTH halves — the live report and the
# local settings checks — instead of the old "Local checks only" wording.
check("B2 the non-obvious facts survive in SHORT form",
      "Live components first, then the local settings checks" in UI
      and "data/config-backups/" in UI
      and "team = assignee + org reports" in ORBIT)
check("B3 the hook exit-code rule is kept (it is NOT self-evident)",
      # 6142e7117962: the rule moved from a 4-line paragraph to the Hooks title tooltip.
      "a PreToolUse hook exiting 2 BLOCKS the call" in UI)

print("\nv631: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
