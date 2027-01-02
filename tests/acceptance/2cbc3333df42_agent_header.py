#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (an ANSWER carries no header; a user turn keeps "YOU"; a delegated turn keeps its) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""2cbc3333df42 — an ANSWER carries no header; a user turn keeps "YOU"; a delegated turn keeps its
sender.

Originally (2026-11-05) every assistant reply was stamped "<agent-id> · LONGRUN". Operator
(2026-11-22, TRAE screenshots): *"perché devi continuamente scrivere A54 · LONGRUN? a cosa
serve? rimuovi quella cosa"*. The assistant header is gone; the per-message copy control
survives on the same line (hover-revealed). A delegated turn still names its sender + subjob,
because a worker must never look like the operator asked it directly.

Deterministic static guards on webui/index.html.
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


results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


HTML = _read_spa(REPO)

check("A1 the assistant label helper is gone (no dead header builder)",
      "function _aiLabel()" not in HTML and "_aiLabel()" not in HTML)
check("A2 no hardcoded assistant header survives",
      '>LONGRUN</div>' not in HTML and "· LONGRUN</div>" not in HTML)
check("A3 an answer's who line carries ONLY the copy control",
      # 2026-01-01 (operator: a message he did NOT type must never read YOU): the
      # label is decided from the recorded source and fails closed — the delegated
      # branch is unchanged, the user branch is now op/unattributed.
      'const _label = _aff ? (_aff + (subjob ? " · " + subjob : ""))' in HTML
      and '(_op ? "YOU" : (_unatt ? "unattributed" : ""))' in HTML
      and 'class="who${_label ? "" : " who-bare"}' in HTML)
check("A4 a user turn keeps YOU and BOTH messages carry the date on the LEFT",
      '(_op ? "YOU"' in HTML and "_dateSpan(ts)" in HTML
      and "_dateSpan(ts) +" in HTML)
check("A5 a delegated turn keeps its sender + subjob attribution",
      "DELEGATED turn keeps its sender + subjob attribution" in HTML
      and '(_aff + (subjob ? " · " + subjob : ""))' in HTML)
check("A6 the copy control is hover-revealed on an answer, not a permanent row",
      ".msg.ai .who .copy { opacity: 0; transition: opacity .12s; }" in HTML
      and ".msg.ai:hover .who .copy, .msg.ai:focus-within .who .copy { opacity: 1; }" in HTML)
check("A7 the THOUGHT blocks draw no who line at all",
      '<div class="who">${esc(_aiLabel())}</div><details class="think' not in HTML
      # 2026-12-13 (operator: one thread style): the think markup moved into the
      # shared `_proseFold` builder, so the literal is gone — the builder must be
      # the single source used by live, persisted, reload and child prose.
      and HTML.count("_proseFold(") >= 4)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
