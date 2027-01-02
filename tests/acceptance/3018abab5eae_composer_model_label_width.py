#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the composer model name uses available room before it ellipsizes.""") — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""3018abab5eae — the composer model name uses available room before it ellipsizes."""
import os
import re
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

HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


check("A1 global model selector has no fixed width cap",
      re.search(r"\.model-btn\s*\{[^}]*\bmax-width\s*:", HTML) is None)
check("A2 composer model button tracks its wrapper and may shrink",
      re.search(
          r"#composerBar \.cb-right \.model-wrap > button \{"
          r"[^}]*max-width:\s*100%;[^}]*min-width:\s*34px;"
          r"[^}]*flex:\s*0 1 auto;",
          HTML,
      ) is not None)
check("A3 model name can shrink without forcing adjacent controls",
      re.search(
          r"#composerBar \.mname \{"
          r"[^}]*min-width:\s*0;[^}]*flex:\s*0 1 auto;"
          r"[^}]*overflow:\s*hidden;[^}]*text-overflow:\s*ellipsis;",
          HTML,
      ) is not None)
check("A4 caret keeps its own width while the name shrinks",
      re.search(r"\.model-btn \.mc \{[^}]*flex:\s*0 0 auto;", HTML) is not None)
check("A5 action buttons remain fixed-size flex items",
      re.search(
          r"#composerBar \.cb-left > button, #composerBar \.qmode-wrap > button,"
          r"\s*#composerBar \.cb-right > button \{ flex:\s*0 0 auto;",
          HTML,
      ) is not None)
check("A6 responsive rules do not reintroduce a model width cap",
      re.search(
          r"#composerBar \.cb-right \.model-wrap > button\s*\{\s*"
          r"max-width:\s*(?:150|118|92)px|"
          r"#composerBar \.cb-right \.model-wrap > button\s*\{[^}]*"
          r"min-width:\s*(?:64|54)px",
          HTML,
      ) is None)
check("A7 the complete model reference remains available in the button tooltip",
      # 2026-12-18: the label now states WHY the model is in use; the tooltip carries the
      # full ref in BOTH branches (a running default and a per-session override).
      'b.title = override' in HTML
      and '("default model \\u2014 now: " + eff' in HTML
      and '("session override \\u2014 this chat uses " + override' in HTML)
check("A8 the composer still stays on one row",
      re.search(
          r"#composerBar \{ display: flex; align-items: center; flex-wrap: nowrap",
          HTML,
      ) is not None)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
