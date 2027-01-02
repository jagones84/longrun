# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the status badge anchors the todo row; the IDs live UNDER it.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""e8372b552f72 — the status badge anchors the todo row; the IDs live UNDER it.

Operator report (mobile chat, then the RH Plan panel): "why not move the agent
id, the todo id and the job id UNDER the done marker, so the text gets the
horizontal space back?". The rows used to be `[done] A8.n28 | label` inline, so
the label lost ~110px in an already narrow column.

Contract:
  A) chat thread  — <summary> is a 2-column grid: [badge + ids] | label, and
     the agent/todo id sits in a COLUMN under the status badge.
  B) RH Plan panel — the same pattern on `.task`: the badge is the first child
     of `.tmeta`; since 2026-11-29 that strip sits on the RIGHT of the label
     (one wrapping line) instead of on a line above it.
  C) nothing is lost — the ids are still painted live (`_paintNode`) and the
     job/subjob chips are still clickable bridges.

Run: python tests/acceptance/e8372b552f72_ui_meta_stack.py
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

TMP = tempfile.mkdtemp(prefix="v630_")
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


def block(selector, text=None):
    """The CSS body of `selector { ... }` (first occurrence)."""
    doc = text if text is not None else UI
    head = selector + " {"
    if head not in doc:
        return ""
    return doc.split(head)[1].split("}")[0]


# ---- A. chat thread ------------------------------------------------------------
sum_css = block(".tctree > summary")
check("A1 the chat summary is ONE column — meta line, then the label (round 174)",
      "display: grid" in sum_css and "grid-template-columns: minmax(0, 1fr)" in sum_css,
      sum_css.strip()[:120])
check("A2 the agent/todo id sits in a COLUMN under the status badge",
      # v906: the second meta item is the ids LINE (todo + job + subjob), not the
      # bare todo id — same position, same column (A3 pins the direction).
      "function _mkSection(" in UI
      and '<summary><span class="tcmeta"><span class="st"></span><span class="tids"></span></span>'
      in UI)
meta_css = block(".tctree .tcmeta")
# 2026-11-22 ROUND 172 (operator: *"per i done dentro la chat accapo c'è A1.n65 — mettilo
# affianco al done, risparmiamo spazio verticale"*): badge and id share ONE row now.
check("A3 .tcmeta puts the id beside the badge (one row)",
      "flex-direction: row" in meta_css and "align-items: center" in meta_css,
      meta_css.strip()[:120])
check("A4 the label owns the remaining width and may wrap anywhere",
      "min-width: 0" in block(".tctree .tclabel")
      and "overflow-wrap: anywhere" in block(".tctree .tclabel"))

# ---- B. RH Plan panel ----------------------------------------------------------
check("B1 the plan row groups every id in ONE .tids line",
      'const ids = `<span class="tids">' in UI
      and UI.find('const ids = `<span class="tids">') < UI.find('const meta = `<span class="st'))
check("B2 the status badge is the FIRST child of .tmeta (ids, deps, evidence after it)",
      # The badge later gained a `title` (the "why this state" tooltip), so the pin
      # asserts the ORDER, not the exact attribute list: badge first, then
      # `${ids}`, then the hover-only `${deps}` chip, then `${ev}`.
      'const meta = `<span class="st ${n.status}"' in UI
      and '>${n.status}</span>${ids}${deps}${ev}' in UI)
tmeta_css = block(".task .tmeta")
# 2026-11-29 (operator): the signals moved from a stacked line above the label to a
# right-aligned strip on the SAME line — the ids still ride beside the badge.
check("B3 .task .tmeta is one right-aligned row of signals",
      "align-items: center" in tmeta_css and "margin-left: auto" in tmeta_css,
      tmeta_css.strip()[:120])
check("B4 .task .tids wraps instead of overflowing the meta column",
      "flex-wrap: wrap" in block(".task .tids"))
check("B5 the row aligns to the TOP so a tall meta never centres the label",
      "align-items: flex-start" in block(".step, .task"))
check("B6 the row is ONE wrapping line — label left, signals right (2026-11-29)",
      ".task { display: flex; flex-wrap: wrap; align-items: baseline;" in UI
      and ".task.stacked" not in UI)

# ---- C. nothing lost -----------------------------------------------------------
check("C1 the chat id is still painted live after a status change",
      # v906: the id LINE (.tids) now carries todo + job + subjob from `_nodeIds`,
      # so a status change repaints all of them, not the bare todo id.
      'const idEl = det.querySelector(".tids");' in UI
      and "idEl.innerHTML = _nodeIds(node);" in UI)
check("C2 the plan chip still prints the todo id",
      'class="tcid" title="node id ${_attr(n.id)}">${esc(_todoid(n))}' in UI)
check("C3 the job/subjob chips are still clickable bridges",
      # v906: ONE builder (`_nodeIds`) and ONE wiring (`_wireJobChips`) serve both
      # the rail and the chat card, so the chips cannot exist in one and not the other.
      # 2026-12-13: the SAME `.jt-job` chip is now emitted in three places (the
      # `_nodeIds` builder, the `_linkJobs` plain-text linkifier, the jobsheet
      # header) — one vocabulary, one wiring (`_wireJobChips` + the document net).
      # Pin the shared class + the one wiring, not the emitter count.
      UI.count('class="jt jt-job"') >= 1
      and "function _wireJobChips(box, n)" in UI
      and "_wireJobChips(el, n);" in UI
      and "window.__jobClickNet" in UI)

print("\nv630: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
