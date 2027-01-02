#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the chat footer says less (composer).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""4aafef005a00 — the chat footer says less (composer).

Operator: the footer carried a placeholder that repeated the shortcut, a native
select with glyph prefixes, a model button showing a doubled provider
(`deepseek/deepseek-…`) and 12/22px of padding.

Contract:
  A) The placeholder is one word; the shortcut stays in the send button tooltip.
  B) the queue/steer mode is ONE icon button with a two-item popup (the native
     <select> and its glyph prefixes are gone; `sf_qmode` is still the single value).
  C) `_modelShort` shows the LAST segment of a `provider:id` or `provider/model`
     ref; the full ref is reachable in the button tooltip.
  D) One tighter padding/gap for the whole footer.

Run: python tests/acceptance/4aafef005a00_composer_density.py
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

TMP = tempfile.mkdtemp(prefix="v637_")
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

# ---- A. placeholder -----------------------------------------------------------
check("A1 the placeholder is one word",
      'placeholder="Message…"' in UI
      and "Message the agent…   (Ctrl+⏎ send)" not in UI)
check("A2 the shortcut is still documented on the send button",
      # 3161b700a577: Enter sends; Shift+Enter (or Ctrl/Cmd+Enter) inserts a newline.
      'title="send (Enter — Shift+Enter for a newline)"' in UI)

# ---- B: queue mode picker -----------------------------------------------------
check("B1 the mode picker is an icon button + a two-item popup (no native select)",
      # 2026-11-07 (operator): "il menu queue steer fallo a icona così occupa meno
      # spazio poi cliccando sopra esce menu queue e steer" — 5c13a2f60615 pins the anatomy.
      'id="qmodeBtn"' in UI and 'id="qmodeMenu"' in UI
      and 'data-qmode="queue"' in UI and 'data-qmode="steer"' in UI
      and '<select id="qmode"' not in UI)
check("B2 the value wiring is untouched (`sf_qmode` stays the one stored value)",
      'localStorage.getItem("sf_qmode") || "queue"' in UI
      and 'localStorage.setItem("sf_qmode", it.dataset.qmode);' in UI)

# ---- C. model label ----------------------------------------------------------
check("C1 the model label drops the PROVIDER prefix (first ':') and keeps the model's last"
      " path segment WITH any `:free`/`:batch` variant tag",
      # 2026-12-13 (operator: *"models ending with :free … are labeled wrong … i read ONLY
      # :free"*): the ref is `<provider>:<model_id>` and the model_id may itself carry the
      # variant tag (`z-ai/glm-5.3-flash:batch`, `meta/muse-ember-1.1:free`), so splitting on
      # the LAST ':' showed only the tag (`free`). The provider is dropped FIRST (only when it
      # carries no '/', so a BARE `org/name:tag` stays intact), then the last path segment.
      'const c = s.indexOf(":");' in UI
      and 'const rest = (c > 0 && s.slice(0, c).indexOf("/") < 0) ? s.slice(c + 1) : s;' in UI
      and 'const j = rest.lastIndexOf("/");' in UI
      and 'Math.max(s.lastIndexOf(":"), s.lastIndexOf("/"))' not in UI)
check("C2 the full ref stays in the tooltip",
      # 2026-12-18: the tooltip states the provenance and carries the full ref in BOTH
      # branches (running default / per-session override).
      'b.title = override' in UI
      and '("default model \\u2014 now: " + eff' in UI
      and '("session override \\u2014 this chat uses " + override' in UI)

# ---- D. footer rhythm --------------------------------------------------------
check("D1 one tighter padding/gap for the footer",
      # 2026-11-01: the "Graphite Instrument" pass set the composer on the shared
      # 4/8/12 scale — 10px/12px vertical, still ONE rule and still tighter than the
      # 14px the density round removed. The old 8/10 pinned a number, not the density.
      "#composer { display: flex; flex-direction: column; gap: 8px; padding: 10px 18px 12px;"
      in UI)

print("\nv637: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
