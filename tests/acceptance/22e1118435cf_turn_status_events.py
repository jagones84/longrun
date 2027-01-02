#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the WebUI renders the two turn events it used to dispatch and drop (IR-9).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""22e1118435cf — the WebUI renders the two turn events it used to dispatch and drop (IR-9).

`model.loading` (a cold-model wait) and `chat.error` (a turn that ended with no reply)
were listed in `_TURN_FEED_KINDS` so the feed dispatched them, but no handler painted
anything: a cold load looked like a frozen session and a failed turn showed nothing
until a reload. This pins that both now have a renderer, that the cold-load state rides
the ONE status bar (`#compactBar`) an in-place animated state — never a chat sentence —
and that a FAILED load cannot leave that bar stuck.

Deterministic: reads `webui/index.html`, no browser, no network.
Run: python3 tests/acceptance/22e1118435cf_turn_status_events.py
"""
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
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# --- the feed actually subscribes to both kinds (else the handler never fires) ------
def kinds_line():
    m = re.search(r"const _TURN_FEED_KINDS = \[(.*?)\];", HTML, re.S)
    return m.group(1) if m else ""


K = kinds_line()
check("A1 chat.error is on the turn feed", '"chat.error"' in K)
check("A2 model.loading is on the turn feed", '"model.loading"' in K)
check("A3 model.load_failed is on the turn feed (a cold load can fail)", '"model.load_failed"' in K)

# --- ONE status-bar painter, reused (never a second lookalike) ---------------------
check("B1 a shared `_statusBarShow` painter exists",
      "function _statusBarShow(why)" in HTML)
check("B2 `compactBarShow` delegates to the shared painter (one bar, one anatomy)",
      "function compactBarShow(sid, why)" in HTML
      and "_statusBarShow(why || \"compacting context\")" in HTML)

# --- model.loading: an in-place animated state, cleared by the next phase/delta -----
ml = re.search(r'addEventListener\("model\.loading"(.*?)\}\);', HTML, re.S)
check("C1 a model.loading handler exists and drives the status bar",
      bool(ml) and "_statusBarShow(" in ml.group(1) and "loading model " in ml.group(1))
check("C2 the loading bar is a NAME + animated dot, not a chat sentence",
      bool(ml) and "who(" not in ml.group(1))

mlf = re.search(r'addEventListener\("model\.load_failed"(.*?)\}\);', HTML, re.S)
check("C3 a model.load_failed handler CLEARS a stuck bar",
      bool(mlf) and "compactBarClear(" in mlf.group(1))

# --- chat.error: the SAME error bubble a reload shows, deduped ---------------------
ce = re.search(r'addEventListener\("chat\.error"(.*?)\}\);', HTML, re.S)
check("D1 a chat.error handler renders a visible bubble", bool(ce) and 'who("ai"' in ce.group(1))
check("D2 the error text matches the persisted reply (stores.ERROR_PREFIX)",
      bool(ce) and "\\u26a0\\ufe0f error: " in ce.group(1))
check("D3 the error handler dedupes against a reply already painted",
      bool(ce) and "dataset.raw" in ce.group(1))
check("D4 a finished turn (.final) and an error leave no status bar behind",
      "compactBarClear(d.session);   // 22e1118435cf: a finished turn leaves no status bar behind" in HTML
      and 'addEventListener("chat.error"' in HTML)

# --- the pre-existing bar contract is intact (d40ea115eddd) -------------------------------
check("E1 the bar is still the aria-live status region",
      '<div id="compactBar" hidden role="status" aria-live="polite"></div>' in HTML)

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
