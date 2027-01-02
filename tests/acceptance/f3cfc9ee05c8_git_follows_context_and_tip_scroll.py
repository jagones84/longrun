#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Source Control follows the session/workspace, and the commit card scrolls.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""f3cfc9ee05c8 — Source Control follows the session/workspace, and the commit card scrolls.

Operator (2026-11-29):
  0) *"se cambio workspace o cambio sessione il cazzo di source control non si sposta
     interamente su quel workspace e sulle repo che contiene"* — `GIT_STATE` lived for the
     whole page and the harness checkout was ALWAYS listed as a fallback, so the selection
     made in workspace A still passed the `known` filter after the switch. 2026-12-04 the
     fallback row is gone from `repogit.repos` itself: only the workspace's own checkout and
     the repositories under it are listed (A8–A10).
  1) *"on mouse on sui commit si apre la finestra ma se è troppo lungo … da mobile appena
     cerco di scrollare con le dita scompare"* — the card clipped its body (`overflow:
     hidden`), took no pointer and hid on any scroll / on leaving the row.
  2) 2026-12-28 *"can't pan and zoom when that commit detail is opened"* — the card's
     `touch-action: pan-y` forbade pinch-zoom and horizontal pan on it, so a gesture
     started on the card did nothing; it is now `manipulation` (B10).

Deterministic, reads `webui/index.html` as text (no browser).
Run: python3 tests/acceptance/f3cfc9ee05c8_git_follows_context_and_tip_scroll.py
"""
import os
import shutil
import subprocess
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

IDX = os.path.join(REPO, "webui", "index.html")
UI = _read_spa(REPO)

_TMP = tempfile.mkdtemp(prefix="sf-v1329-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(_TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:240]) if detail and not ok else ""))


def block(sel):
    i = UI.find(sel + " {")
    return UI[i:UI.find("}", i)] if i >= 0 else ""


# ---- A. the panel follows the session AND the workspace ----------------------
check("A1 a page-wide forget exists and drops the in-memory selection",
      "function _gitForget()" in UI and "GIT_STATE.sel = []; GIT_STATE.repo = \"\";" in UI)
check("A2 a WORKSPACE change also drops this session's stored checkout",
      "function _gitForgetSession()" in UI
      and "removeItem(_gitSelKey())" in UI and "removeItem(_gitRepoKey())" in UI)
check("A3 a checkout is only kept when it lives inside the resolved workspace",
      "function _gitInWs(path, ws)" in UI
      and 'String(path).indexOf(w + "/") === 0' in UI)
check("A4 loadGit filters the stored selection by repository AND workspace",
      "known.indexOf(p) >= 0 && _gitInWs(p, ws)" in UI)
check("A5 the fallback is the workspace's OWN checkout, not any repo",
      "GIT_STATE.repos.find(x => !x.nested) || GIT_STATE.repos[0]" in UI)
check("A6 a session switch forgets first, then reloads the open panel",
      "_gitForget();\n  if (_gitOpen()) loadGit();" in UI)
check("A7 a workspace change forgets the session's choice and reloads",
      "function _afterWorkspaceChange()" in UI
      and "_gitForgetSession();\n  if (_gitOpen()) loadGit();" in UI)


def _mk(path):
    os.makedirs(path, exist_ok=True)
    for argv in (["init", "-q", "-b", "main"], ["config", "user.email", "f3cfc9ee05c8@example.com"],
                 ["config", "user.name", "f3cfc9ee05c8"], ["config", "commit.gpgsign", "false"]):
        subprocess.run(["git"] + argv, cwd=path, capture_output=True, text=True)
    with open(os.path.join(path, "a.txt"), "w", encoding="utf-8") as f:
        f.write("one\n")
    subprocess.run(["git", "add", "-A"], cwd=path, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-qm", "first"], cwd=path, capture_output=True, text=True)
    return path


_ws = _mk(os.path.join(_TMP, "ws"))
_rows = G.repos(_ws)["repos"]
check("A8 a workspace with its OWN repo lists exactly that checkout",
      [os.path.realpath(r["path"]) for r in _rows] == [os.path.realpath(_ws)],
      [r["path"] for r in _rows])
_scratch = os.path.join(_TMP, "scratch")
os.makedirs(_scratch, exist_ok=True)
_rows2 = G.repos(_scratch)["repos"]
# 2026-12-04 (operator: *"if the workspace is set to a place only repositories of that
# place (and nested) can be showed, not the default longrun"*): the harness checkout
# used to be substituted here, so a scratch workspace showed ANOTHER tree's branch in
# its Source Control panel. An empty list is the honest answer; the panel states it.
check("A9 a workspace with NO repo lists NOTHING (the harness checkout is never a row)",
      _rows2 == [], [r["path"] for r in _rows2])
_nested_parent = os.path.join(_TMP, "parent")
os.makedirs(_nested_parent, exist_ok=True)
_nested_inner = _mk(os.path.join(_nested_parent, "inner"))
_rows3 = G.repos(_nested_parent)["repos"]
check("A10 a non-repo workspace lists the repository NESTED in it (and only that)",
      [os.path.realpath(r["path"]) for r in _rows3] == [os.path.realpath(_nested_inner)]
      and _rows3[0].get("nested") is True,
      [r["path"] for r in _rows3])

# ---- B. the commit card is scrollable and survives the pointer/finger --------
tip = block("#gitTip")
check("B1 the card takes the pointer and contains its overscroll",
      "pointer-events: auto" in tip and "overscroll-behavior: contain" in tip,
      tip[:160])
check("B2 the message body SCROLLS instead of being clipped",
      "overflow-y: auto" in block("#gitTip .gittip-body"),
      block("#gitTip .gittip-body")[:160])
check("B3 leaving the row only SCHEDULES the hide (grace for reaching the card)",
      "function _gitTipHideSoon()" in UI
      and 'row.addEventListener("mouseleave", () => { clearTimeout(_gitTipTimer); _gitTipHideSoon(); });' in UI)
check("B4 the card keeps itself open (enter cancels the hide) and stops wheel bubbling",
      't.addEventListener("mouseenter", () => clearTimeout(_gitTipHideTimer));' in UI
      and 't.addEventListener("wheel", ev => ev.stopPropagation(), { passive: true });' in UI)
check("B5 scrolling the CARD's own body never closes it",
      'const t = ev.target;\n      if (t && t.closest && t.closest("#gitTip")) return;' in UI)
check("B6 a tap outside the card (or its row) closes it",
      'if (t && t.closest && (t.closest("#gitTip") || t.closest(".gitgrow"))) return;' in UI)
check("B7 a long press opens the card on a phone (no hover exists there)",
      'row.addEventListener("touchstart", ev => {' in UI
      and 'row.addEventListener("touchmove", ev => {' in UI
      and 'row.dataset.tiplock = "1";' in UI)
check("B8 the long press does not also toggle the commit",
      'if (row.dataset.tiplock) { delete row.dataset.tiplock; return; }' in UI)
check("B9 the native context menu is suppressed while the card is open",
      'row.addEventListener("contextmenu", ev => { if (_gitTipRow === row) ev.preventDefault(); });' in UI)
check("B10 the open card still lets the page pan and pinch-zoom (manipulation, not pan-y)",
      "touch-action: manipulation" in tip and "touch-action: pan-y" not in tip,
      tip[-240:])

print("---")
okc = sum(results)
print("\nv1329: %d/%d PASS" % (okc, len(results)))
shutil.rmtree(_TMP, ignore_errors=True)
sys.exit(0 if okc == len(results) else 1)
