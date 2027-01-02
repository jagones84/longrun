#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the RH Plan / chat-thread todo row: badge + ids on one line, the label on its) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""dc56b5ae0fd6 — the RH Plan / chat-thread todo row: badge + ids on one line, the label on its
own full-width line under it.

Original scope (JAG-455): a todo row was one flat flex line
`[status] [id] [JN] [JN.x] [label …]`; when the label wrapped past two lines a JS
measurement moved it under the status/ID.

2026-11-22 ROUND 174 (operator: *"i todo in chat thread non possono contenere il testo
tutto a destra … deve stare in basso al done e Jx number così può occupare lo spazio
orizzontale invece di essere schiacciato"*). The wrapped-or-not split is gone: EVERY row
is the stacked shape, so the label always starts at the row's left edge at full width —
on a narrow Plan panel the flex row started it mid-row for any ordinary label. The JS
measuring pass (`_markWrappedTasks`, the `.stacked` class, the ResizeObserver) existed
only to decide WHEN to stack, so it is deleted with the fallback.

Deterministic, reads the sources as text (no browser).
Run: python3 tests/acceptance/dc56b5ae0fd6_plan_row_wrap.py

2026-11-29 (operator: *"perché i todo occupano tutto questo spazio verticale? metti i segnali
a destra, rimpiccioliscili"*): the stacked shape became ONE wrapping flex line — label left,
status · ids · ⚠ count · rewind right. Measured on the live page (CDP): a wide Plan panel row
went from ~68px (three lines) to 26.8px.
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

IDX = os.path.join(REPO, "webui", "index.html")

idx = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- 1. the row is split into meta + main -----------------------------------
check("1a the row has a meta group", 'class="tmeta"' in idx)
check("1b the row has a main group", 'class="tmain"' in idx)
check("1c the label is its own span", 'class="tlabel"' in idx)
check("1d the per-todo rewind button is kept", 'class="task-rw"' in idx)
check("1e the label group comes first, the signals after it",
      '<span class="tmain">${body}</span><span class="tmeta">${meta}</span>' in idx)

# ---- 2. the CSS: label left, one right-aligned signal strip ----------------
check("2a .tmeta / .tmain are flex rows",
      ".task .tmeta { display: flex;" in idx and ".task .tmain { display: flex;" in idx)
check("2b the row is a WRAPPING flex line — label left, signals right (2026-11-29)",
      ".task { display: flex; flex-wrap: wrap; align-items: baseline;" in idx)
check("2c the label takes the remaining width and wraps in place",
      ".task .tmain { display: flex; flex-wrap: wrap; min-width: 0; flex: 1 1 auto;" in idx
      and ".task .tlabel { flex: 0 1 auto; }" in idx)
check("2d status and id stay together in ONE right-aligned meta strip",
      ".task .tmeta { display: flex; flex-wrap: wrap; align-items: center;" in idx
      and "margin-left: auto;" in idx.split(".task .tmeta {")[1].split("}")[0])

# ---- 3. the two-lines measurement is gone (it only chose when to stack) -----
check("3a the measuring pass is deleted, not dormant", "function _markWrappedTasks" not in idx)
check("3b no caller survives it", "_markWrappedTasks(" not in idx)
check("3c the conditional `.stacked` variant is gone (the row IS the stacked shape)",
      ".task.stacked" not in idx and 'classList.add("stacked")' not in idx)
check("3d the chat-thread todo summary is the same anatomy",
      ".tctree > summary" in idx
      and "display: grid; grid-template-columns: minmax(0, 1fr); align-items: start;" in idx
      and ".tctree .tcmeta { display: flex; flex-direction: row; align-items: center; gap: 6px; }" in idx)

print("---")
okc = sum(results)
print("\nv439: %d/%d PASS" % (okc, len(results)))
sys.exit(0 if okc == len(results) else 1)
