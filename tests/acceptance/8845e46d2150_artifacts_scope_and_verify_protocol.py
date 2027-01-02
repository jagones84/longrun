#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (My Artifacts lists FOLDERS (this session's, or every session's), and the) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""8845e46d2150 — My Artifacts lists FOLDERS (this session's, or every session's), and the
rules say how to verify a change.

Operator: *"if i put this session disappear the artifacts!!! all counted zero. BUG! please
write in the project rules general way to verify after coding"*, then, after the first fix
turned the session into a per-row filter: *"failed. was good before. session show files in
the workspace of the session selected in session panel. all consider all session workspaces
files whats difficult its simple"* and *"what the fuck that menu stand for? it has just ONE
session listed kb test what does it mean? i told to verify!!"*.

So the page asks ONE question — WHICH FOLDERS — with two answers, both read from the disk:
  * `session`  → the workspace folder of the session the Sessions panel has open;
  * `all`      → the UNION of every session's workspace folder (`scope=sessions`).
A per-row session filter is NOT the question ("kb test" alone was the answer to a question
nobody asked), and the 2026-11-14 scope that read a session's EDIT JOURNAL is the defect
that zeroed the page: a journal is not a folder.

Locked here:
  A1 the route resolves the folders from the session store, never from the client;
  A2 the union walks each distinct root once, drops nested roots, shares one file budget,
     and stamps each row with the root it was found under;
  A3 the union really dedupes (a workspace inside another lists its file once);
  A4 the single-folder scan keeps its shape and now names its root on every row;
  B1 the page's two queries (workspace / sessions) and no third;
  B2 the control's two options come from the sessions panel, never from the rows;
  B3 choosing an option re-queries (a different folder is a different answer);
  B4 an empty answer names the folder and offers the other scope;
  B5 the per-row session filter and the journal route are gone;
  C1 a file no session wrote wears its FOLDER's name, not the word "workspace";
  D1 the project rules carry the general verification protocol;
  D2 `UserPrompts.md` carries the app-wide rule (a view never empties itself).

Deterministic: no model, no network, no server. Run:
python3 tests/acceptance/8845e46d2150_artifacts_scope_and_verify_protocol.py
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

TMP = tempfile.mkdtemp(prefix="v1004-")
OUTER = os.path.join(TMP, "outer")
INNER = os.path.join(OUTER, "inner")
SIDE = os.path.join(TMP, "side")
for _d in ("config", "sessions", "edits", "runs", "graphs", OUTER, INNER, SIDE):
    os.makedirs(os.path.join(TMP, _d) if not _d.startswith(TMP) else _d, exist_ok=True)
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_BROWSE_ROOTS"] = TMP
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import edits as E          # noqa: E402
from longrun.core import api_v02 as A         # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


ui = _read_spa(REPO)
# 2026-12-05: `.trae/rules/` is GITIGNORED — fall back to empty when the
# operator's local file is absent (a worktree/clean clone has none).
# 2026-12-13: project_rules.md is now an INDEX — the verification protocol lives
# in quality-gates.md. Read the whole rules dir, not just the index (batch-30
# proved the same drift for the webui rules in 4665f22163ae).
import glob as _glob
_rules_dir = os.path.join(REPO, ".trae", "rules")
rules = ("\n".join(open(_p, encoding="utf-8").read()
         for _p in sorted(_glob.glob(os.path.join(_rules_dir, "*.md"))))
         if os.path.isdir(_rules_dir) else "")
ups = read("UserPrompts.md")
backend = read("src/longrun/core/api_v02.py")
edits_src = read("src/longrun/tools/edits.py")

# --- A: the union is the folder set, resolved on the server -------------------
check("A1 the route resolves the folders from the session store (never the client)",
      'if scope == "sessions":' in backend
      and "stores_mod.list_sessions()" in backend
      and "_safe_fs_path(ws, allowed)" in backend
      and "edits_mod.workspaces_artifacts(" in backend)
check("A2 the union drops nested roots and gives each root its own budget",
      "def workspaces_artifacts(roots" in edits_src
      and 'p.startswith(k.rstrip(os.sep) + os.sep)' in edits_src
      and "_scan_root(root, kind, needle, own, MAX_WORKSPACE_FILES)" in edits_src
      and "budget - scanned" not in edits_src)
check("A3 each row says which root it was found under",
      '"exists": True, "workspace": root' in edits_src)

write(os.path.join(OUTER, "report.html"), "<h1>outer</h1>\n")
write(os.path.join(INNER, "notebook.md"), "# inner\n")
write(os.path.join(SIDE, "sheet.csv"), "a,b\n1,2\n")
union = E.workspaces_artifacts([INNER, OUTER, SIDE])
names = sorted(r["name"] for r in union["artifacts"])
check("A4 the union lists each file ONCE, nested folder folded into its parent",
      names == ["notebook.md", "report.html", "sheet.csv"]
      and sorted(union["workspaces"]) == sorted([os.path.realpath(OUTER), os.path.realpath(SIDE)]),
      {"names": names, "workspaces": union["workspaces"]})
check("A5 the union names its scope and stamps every row with its folder",
      union.get("scope") == "sessions" and union.get("count") == 3
      and {r["workspace"] for r in union["artifacts"]} == {os.path.realpath(OUTER), os.path.realpath(SIDE)},
      union.get("count"))
one = E.workspace_artifacts(OUTER)
check("A6 the single-folder scan keeps its shape and now names its root",
      one.get("scope") == "workspace" and one.get("count") == 2
      and {r["workspace"] for r in one["artifacts"]} == {OUTER}, one.get("count"))
check("A7 a kind filter applies inside the union",
      sorted(r["name"] for r in E.workspaces_artifacts([OUTER, SIDE], kind="html")["artifacts"])
      == ["report.html"])

# --- B: the page's one question, two answers ---------------------------------
load = ui[ui.find("async function loadArtifacts()"):][:3200]
check("B1 the page asks two folder questions and no third",
      # 2026-12-07: the hardcoded `limit: "500"` was removed (operator: "niente
      # hardcoding, settabile dalla webui"). The cap is `limits.artifacts_list_limit`,
      # enforced server-side in `tools/edits.py::_artifact_limit`, so the page sends
      # only the scope and names the cap it gets back.
      'new URLSearchParams({ scope: "sessions" })' in load
      and 'new URLSearchParams({ scope: "workspace", workspace: _art.ws })' in load
      and 'limit: "500"' not in load
      and 'qs.set("session"' not in load and "scope: \"journal\"" not in load)
check("B2 the control's options come from the sessions panel, never from the rows",
      # 2026-11-18: the labels now name FOLDERS ("This session's folder" / "All
      # sessions' folders") because that is what these two scopes answer, while the
      # RH Workspace panel lists the session's journal — a different set.
      'const opts = [["session", "This session\'s folder · " + mine]' in ui
      and '["all", "All sessions\' folders · " + n + " folder"' in ui
      and "const mine = _art.titles[sessionId] || _art.wsName" in ui
      and "_art.all.forEach(a => { seen[a.session" not in ui)
check("B3 choosing an answer re-queries the folder (never filters the old rows)",
      "ss.onchange = () => { _art.scope = ss.value; loadArtifacts(); };" in ui)
check("B4 an empty answer names the folder and offers the other scope",
      'no artifact-typed files in " + esc(_art.wsName || "this folder")' in ui
      and 'data-scope="all"' in ui and "show all sessions" in ui
      and "no artifact-typed files in the workspaces of these sessions" in ui)
art = ui[ui.find("const ART_KIND_ORDER"):]
art = art[:art.find("function _artThumbDrop(")]
check("B5 the per-row session filter and the journal route are gone",
      "_art.sess" not in art and "_artSessMatch" not in art and "data-clear-sess" not in art
      and '"__none__"' not in art)
check("C1 a file no session wrote wears its folder's name",
      "function _artFolderName(p)" in ui
      and "esc(a.session ? (_art.titles[a.session] || a.session) : _artFolderName(a.workspace))" in ui)
check("C2 the counter names the scope it is counting",
      '_art.scope === "all" ? " · all sessions" : " · " + (_art.wsName || "this folder")' in ui)
check("C3 the control is named for what it does (a11y, one vocabulary)",
      'aria-label="list this session\'s workspace folder or every session\'s folder"' in ui)

# --- D: the protocol the operator asked to have written down ------------------
# 2026-12-05: the rules doc is GITIGNORED — its content pins hold only in the
# operator's own checkout; skipped (not failed) where the file is absent.
if not rules:
    print("SKIP D1/D1b/D1c: .trae/rules/project_rules.md is gitignored and absent here")
else:
    check("D1 the rules carry the general verification protocol",
          # 2026-12: the rules are split by topic; the heading was shortened to
          # "## Verification after coding" (quality-gates.md) and the numbered
          # protocol 1..7 is unchanged.
          "## Verification after coding" in rules
          and all(("%d. **" % n) in rules for n in range(1, 8)))
    check("D1b the Workflow line points at it instead of describing a second time",
          # 2026-12: the pointer now reads "output is verified (`quality-gates.md`
          # §Verification)" (coding-workflow.md) — the same one-home pointer.
          "`quality-gates.md` §Verification" in rules)
    check("D1c the protocol names the states that broke these rounds",
          # 2026-12: the states are the zoomed-layout trap, now worded "Measure the
          # RENDER, not the CSS" (devtools.md), and "a change that can EMPTY a list
          # is tested in the emptying state" (quality-gates.md).
          "Measure the RENDER, not the CSS" in rules
          and "EMPTY a list is tested in the emptying state" in rules)
check("D2 UserPrompts carries the app-wide rule",
      "## 5. Lists, filters and empty states" in ups
      and "a view never empties itself" in ups
      and "5.1" in ups and "5.2" in ups and "5.3" in ups and "5.4" in ups
      and "implement §1–§5 literally" in ups)

print("---")
passed = sum(RESULTS)
print("8845e46d2150: %d/%d PASS" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
