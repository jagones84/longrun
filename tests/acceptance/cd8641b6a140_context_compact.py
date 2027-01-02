#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Context panel is a stat readout; the session role starts open.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""cd8641b6a140 — the Context panel is a stat readout; the session role starts open.

Operator report (screenshot of the RH Context panel): two full-width buttons
stacked, an essay about the dry-run and a card of chrome around every number —
~40% of the panel was dead space. And the Rules panel opened the session ROLE.md
editor expanded on every load.

Contract:
  A) Context: numbers + meter stay, the two actions are ONE row of inline text
     actions, and the dry-run is a COLLAPSED <details> with no prose.
  B) Rules: the session role <details> is rendered OPEN by default (collapse on
     demand), per the 2026-12-16 operator order ('rules save must not collapse');
     the header line carries the identity only — no explanatory sentence.

Superseded 2026-12-16: the operator ordered the role editor not to collapse on
save, so it opens by default. B1 below is pinned to that shipped contract.

Run: python tests/acceptance/cd8641b6a140_context_compact.py
"""
import os
import sys
import tempfile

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

TMP = tempfile.mkdtemp(prefix="v632_")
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


def block(selector):
    head = selector + " {"
    return UI.split(head)[1].split("}")[0] if head in UI else ""


# ---- A. Context panel ----------------------------------------------------------
check("A1 the two actions share ONE row of inline text actions",
      '<div class="ctxacts">' in UI and 'id="compactBtn" class="lnk"' in UI
      and 'class="lnk" data-call="openSettings" data-args=\'["compaction"]\'' in UI)
check("A2 the full-width button rule is gone (no 100% bar)",
      "#inspector #compactBtn" not in UI and "width: 100%; margin: 2px 0 8px;" not in UI)
check("A3 the dry-run is a COLLAPSED row with a two-word summary",
      '<details class="dryrun u-mt6">' in UI
      and "<summary>dry-run next turn</summary>" in UI
      and "Dry-run the next turn</b> — exactly what the assembler would send" not in UI)
check("A4 every stat id still exists (nothing lost by compacting)",
      all(t in UI for t in ('id="ctxPct"', 'id="ctxBar"', 'id="ctxState"',
                            'id="ctxMsgs"', 'id="ctxTok"', 'id="ctxBudget"', 'id="ctxCats"')))
check("A5 compacting shows a busy state on the inline action",
      'btn.classList.add("busy")' in UI and 'btn.textContent = "compacting…"' in UI
      and 'btn.textContent = "compact"' in UI)
check("A6 the actions sit INSIDE the stats card (compact readout)",
      UI.index('class="ctxacts"') < UI.index('id="ctxCats"'))

# ---- B. Rules panel ------------------------------------------------------------
check("B1 the session role row starts OPEN (collapse on demand)",
      '_rulesRow("role", "session role"' in UI
      and '!!(role && role.text), true));' in UI)
check("B2 the header line is identity only (no explanatory sentence)",
      "agent identity (roster); the role text below" not in UI
      and '"ad-hoc session (no agent)"' in UI)
check("B3 the role editor keeps its save path (nothing lost)",
      'id="rule_role"' in UI or 'id="\' + id + \'"' in UI)

# ---- C. dead chrome ------------------------------------------------------------
check("C1 the labelled hide-empty row left no dead CSS",
      ".rail-filter {" not in UI)
check("C2 the rail toolbar is still ONE row",
      'class="rail-tools" role="toolbar"' in UI)

print("\nv632: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
