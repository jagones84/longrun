#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (every browser window in the app creates a folder, with ONE affordance.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""2decf525fbe8 — every browser window in the app creates a folder, with ONE affordance.

The folder picker (#dirPicker), the workspace FILE picker (#pickModal) and the
editor's file tree are the app's browsers. None could create a folder; the first
cut of this fix added a ＋ button AND a "create" button, which was the redundant
design the operator rejected. The shipped contract:

  * ONE create affordance per browser (＋); it reveals ONE naming field;
  * Enter creates, Esc (or ＋ again) cancels — no second control;
  * a successful create OPENS/REVEALS the new folder, so creating and selecting
    are one flow;
  * all three surfaces draw the same row anatomy from the shell's `uiIcon`
    vocabulary (folder/file), not emoji;
  * the server door `POST /api/fs/mkdir` is sandboxed like every fs route.

Source contract + executed backend checks; no server, no model.

Run: python3 tests/acceptance/2decf525fbe8_folder_create.py
"""
import os
import shutil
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


UI = _read_spa(REPO)
with open(os.path.join(REPO, "webui", "assets", "editor.js"), encoding="utf-8") as fh:
    ED = fh.read()
with open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8") as fh:
    API = fh.read()

results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    """Record one contract for the folder-create flow."""
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def _function_body(source: str, name: str, next_name: str) -> str:
    start = source.find(name)
    end = source.find(next_name, start + len(name))
    return source[start:end] if start >= 0 and end > start else ""


create = _function_body(UI, "async function createDir()", "function pickCurrentDir")
pick_create = _function_body(UI, "async function pickCreateDir()", '$("pickNewName").addEventListener')
tree_create = _function_body(ED, "async function treeNewDir()", "function renderTree")
_dir_form = _function_body(UI, '<div id="dirNewForm"', "</div>")

# --- A: ONE create affordance, one naming field -------------------------------
check("A1 the folder picker has a ＋ button named 'new folder'",
      'id="dirNewToggle" data-call="dirNewToggle" title="new folder" aria-label="new folder"' in UI,
      "dirNewToggle")

check("A2 there is NO second create control (the rejected '＋ + create' pair)",
      'data-call="createDir"' not in UI and "<button" not in _dir_form,
      "naming row has no button")

check("A3 the naming field creates on Enter and cancels on Esc, with no button",
      'id="dirNewName"' in UI and 'data-key-fn="createDir"' in UI
      and 'e.key === "Escape") { e.stopPropagation(); dirNewToggle(); }' in UI,
      "Enter / Esc")

# --- B: create == select ------------------------------------------------------
check("B1 createDir posts the folder shown in the picker",
      '"/api/fs/mkdir"' in create and "path: _dirState.path" in create,
      "POST /api/fs/mkdir")

check("B2 the session is named, so a workspace outside the roots still works",
      "session: sid" in create
      and 'const sid = (typeof sessionId !== "undefined" && sessionId) ? sessionId : "";' in create,
      "session=<sid>")

check("B3 a successful create OPENS the new folder (save then picks it)",
      "await loadDirs(d.path);" in create and '"created " + d.path' in create,
      "create → enter → save")

check("B4 a failure is shown in the picker, never swallowed",
      "error: " in create and 'if (!d || d.error)' in create,
      "dirResult")

# --- C: the SAME behaviour in the workspace FILE picker -----------------------
check("C1 the file picker carries the same ＋ create affordance",
      'id="pickNewDir" data-call="pickNewDirToggle" title="new folder" aria-label="new folder"' in UI
      and '$("pickNewDir").hidden = !_pickFs;' in UI,
      "pickNewDir")

check("C2 its naming field is the same single row, Enter/Esc",
      'id="pickNewName"' in UI and 'data-key-fn="pickCreateDir"' in UI
      and "function pickNewDirToggle()" in UI,
      "pickNewForm")

check("C3 create opens the new folder in the picker",
      '"/api/fs/mkdir"' in pick_create and "await openFsPicker(d.path);" in pick_create,
      "create → enter")

check("C4 the file rows use the drawn vocabulary, not colour emoji",
      # 2026-12-13: the file ROWS live in the composer module; the emoji ban is
      # scoped there (an unrelated job-picker row elsewhere may still use 📁).
      all(t in UI for t in ('icon: "folder"', 'icon: "file"', 'icon: "up"'))
      and '"📁 "' not in open(os.path.join(REPO, "webui", "assets", "app", "06-composer.js"),
                              encoding="utf-8").read()
      and '📄", label:' not in open(os.path.join(REPO, "webui", "assets", "app", "06-composer.js"),
                                    encoding="utf-8").read(),
      "uiIcon folder/file/up")

# --- D: the editor tree, same anatomy + same single control -------------------
check("D1 the tree header has the ＋ create affordance",
      'class="ed-newdir ghost" title="new folder" aria-label="new folder"' in ED,
      "ed-newdir")

check("D2 the tree has one naming field (kept across reloads)",
      'class="ed-newname"' in ED and 'c.classList.contains("ed-newname")' in ED,
      "ed-newname survives treeClear")

check("D3 creating from the tree posts the same route and reveals the folder",
      '"/api/fs/mkdir"' in tree_create and "revealInTree(d.path)" in tree_create,
      "POST /api/fs/mkdir + reveal")

check("D4 tree rows are drawn (twisty + uiIcon), not emoji text",
      "function treeRowNode(" in ED and 'window.uiIcon ? window.uiIcon(kind)' in ED
      and 'tw.textContent = o.dir ? "▸" : "";' in ED
      and "row.textContent = (kids.hidden ?" not in ED,
      "one row anatomy")

# --- E: the server door -------------------------------------------------------
check("E1 api_v02 serves POST /api/fs/mkdir",
      'path == "/api/fs/mkdir"' in API and "fs_mkdir(body)" in API,
      "route")

_fs_mkdir = _function_body(API, "def fs_mkdir(body)", "\n# ---------------------------------------------------------------------------")
check("E2 the door is sandboxed by the same allowed roots as the picker",
      "_fs_allowed_roots(b)" in _fs_mkdir and "_safe_fs_path(" in _fs_mkdir,
      "browse roots + session workspace")

check("E3 it asks the fs.write hard-deny judge and never nests a path",
      '_fs_deny(p, "fs.write")' in _fs_mkdir
      and '("/", "\\\\", "\\0")' in _fs_mkdir,
      "one rule, one answer")

# --- F: executed, no server ---------------------------------------------------
TMP = tempfile.mkdtemp(prefix="sf-v1481-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_WORKSPACES_ROOT"] = os.path.join(TMP, "ws")
ROOTS = os.path.join(TMP, "roots")
OUTSIDE = os.path.join(TMP, "outside")
os.makedirs(ROOTS)
os.makedirs(os.path.join(OUTSIDE, "sub"))
os.environ["LONGRUN_BROWSE_ROOTS"] = ROOTS
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import api_v02  # noqa: E402

_made = api_v02.fs_mkdir({"path": ROOTS, "name": "alpha"})
check("F1 a new folder is created and its absolute path returned",
      _made.get("ok") is True and os.path.isdir(os.path.join(ROOTS, "alpha"))
      and _made.get("path") == os.path.join(ROOTS, "alpha"), _made)

_dup = api_v02.fs_mkdir({"path": ROOTS, "name": "alpha"})
check("F2 an existing name is refused instead of reused",
      "already exists" in (_dup.get("error") or ""), _dup)

_nest = api_v02.fs_mkdir({"path": ROOTS, "name": "a/b"})
check("F3 a nested name is refused (mkdir is never recursive)",
      "path separators" in (_nest.get("error") or ""), _nest)

_dots = api_v02.fs_mkdir({"path": ROOTS, "name": ".."})
check("F4 '..' is refused", "path separators" in (_dots.get("error") or ""), _dots)

_empty = api_v02.fs_mkdir({"path": ROOTS, "name": "  "})
check("F5 a blank name is refused", "path separators" in (_empty.get("error") or ""), _empty)

_out = api_v02.fs_mkdir({"path": OUTSIDE, "name": "nope"})
check("F6 a parent outside the roots is refused",
      _out.get("error") == "path outside allowed roots", _out)

_nopath = api_v02.fs_mkdir({"name": "x"})
check("F7 a missing parent is refused (never the server's cwd)",
      "required" in (_nopath.get("error") or ""), _nopath)

_orig_ws = api_v02._session_ws
api_v02._session_ws = lambda sid: (OUTSIDE, {"id": sid})
_sess = api_v02.fs_mkdir({"path": OUTSIDE, "name": "inside", "session": "s1"})
api_v02._session_ws = _orig_ws
check("F8 naming the session allows that session's own workspace",
      _sess.get("ok") is True and os.path.isdir(os.path.join(OUTSIDE, "inside")), _sess)

shutil.rmtree(TMP, ignore_errors=True)

print("---")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
