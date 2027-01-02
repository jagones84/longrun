#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the diff's SCOPE and its scrolling (the operator's GitLens rule).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""2b6afea328a8 — the diff's SCOPE and its scrolling (the operator's GitLens rule).

Operator: *"clicking on the diffs … shall open only those diffs not the whole diff.
the whole diff opens clicking on the source control file changes menu … also the
scrolling bar in diff … i cannot scroll theres no pointer and clicking in rg side
will not jump code to that point … don't duplicate code"*.

Pins:
  * a transcript card's diff is THAT call's edit (`edits.diff(..., at=ts)`), while
    the whole-file reading stays the default (the Source Control panel's);
  * the journal ref travels in the tool result (`data.edit`) — one write, one ts;
  * the journal folds long unchanged runs with the SAME collapser as the git panel
    (`repogit.collapse_rows`, one name);
  * the WebUI has ONE diff renderer (`_openDiffView`) fed by both surfaces, and the
    right rail is the scrollbar (thumb + click/drag to jump).

Deterministic, no server, no network.
Run: python3 tests/acceptance/2b6afea328a8_diff_scope_and_scroll.py
"""
import json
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

TMP = tempfile.mkdtemp(prefix="sf-v1326-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.environ["LONGRUN_OPTIMIZER"] = "0"
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.tools import edits as E           # noqa: E402
from longrun.tools import tools as T           # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


# --- 1. one collapser, public --------------------------------------------------
check("repogit: the fold is public as `collapse_rows` (one name, no `_collapse`)",
      callable(getattr(G, "collapse_rows", None)) and not hasattr(G, "_collapse"))
rows = [{"t": "ctx", "l": str(i), "r": str(i)} for i in range(30)]
rows.append({"t": "add", "l": "", "r": "X"})
rows += [{"t": "ctx", "l": str(i), "r": str(i)} for i in range(30)]
folded = G.collapse_rows(rows)
check("collapse_rows: a long unchanged run is ONE skip row",
      [r["t"] for r in folded].count("skip") == 2, str([r["t"] for r in folded])[:120])

# --- 2. the journal diff: whole session vs ONE call -----------------------------
KEY = "sess-2b6afea328a8"
f = os.path.join(TMP, "target.py")
lines = ["line %d" % i for i in range(1, 61)]
def put(text):
    with open(f, "w", encoding="utf-8") as fh:
        fh.write(text)
    return text

before1 = put("\n".join(lines) + "\n")
after1 = "\n".join(lines[:10] + ["FIRST EDIT"] + lines[10:]) + "\n"
r1 = E.record(KEY, f, before1, after1, "modified")
put(after1)
check("record: answers the entry's ts (the card's key to its own edit)",
      r1.get("ok") is True and isinstance(r1.get("ts"), float), str(r1)[:160])
check("record: answers the entry's own +A/−D (what the card shows)",
      r1.get("add") == 1 and r1.get("del") == 0, str(r1)[:120])

before2 = after1
after2 = ("\n".join(after1.splitlines()[:40] + ["SECOND EDIT"]
                    + after1.splitlines()[40:]) + "\n")
r2 = E.record(KEY, f, before2, after2, "modified")
put(after2)

agg = E.diff(KEY, f)
one1 = E.diff(KEY, f, at=r1["ts"])
one2 = E.diff(KEY, f, at=r2["ts"])


def changed(d):
    """The text of the CHANGED rows only — a later edit's context legitimately
    contains the earlier one, so `ctx` rows must not count as "that diff"."""
    return " ".join([r.get("l", "") + " " + r.get("r", "") for r in d.get("rows") or []
                     if r.get("t") in ("add", "del", "chg")])


def texts(d):
    return " ".join([r.get("l", "") + " " + r.get("r", "") for r in d.get("rows") or []])
check("diff (no ts): the whole session's change to the file (both edits)",
      "FIRST EDIT" in changed(agg) and "SECOND EDIT" in changed(agg) and agg.get("edits") == 2,
      "%s edits=%s" % (str(agg.get("add")) + "+/" + str(agg.get("del")) + "-", agg.get("edits")))
check("diff (at=first ts): ONLY the first call's change",
      "FIRST EDIT" in changed(one1) and "SECOND EDIT" not in texts(one1)
      and one1.get("scope") == "edit" and one1.get("edits") == 1,
      "scope=%s edits=%s" % (one1.get("scope"), one1.get("edits")))
check("diff (at=second ts): ONLY the second call's change",
      "SECOND EDIT" in changed(one2) and "FIRST EDIT" not in changed(one2),
      str(changed(one2))[:160])
check("diff: the per-edit numbers are that call's, not the file's net",
      (one1.get("add"), one1.get("del")) == (1, 0)
      and (one2.get("add"), one2.get("del")) == (1, 0)
      and (agg.get("add"), agg.get("del")) == (2, 0),
      "one1=%s one2=%s agg=%s" % ((one1.get("add"), one1.get("del")),
                                  (one2.get("add"), one2.get("del")),
                                  (agg.get("add"), agg.get("del"))))
check("diff: an unknown ts lands on the nearest entry instead of failing",
      E.diff(KEY, f, at=0.0).get("ok") is not False and E.diff(KEY, f, at=0.0).get("rows"))
check("diff: each single edit folds its long unchanged runs to `skip` rows",
      any(r["t"] == "skip" for r in one1.get("rows") or []),
      str([r["t"] for r in (one1.get("rows") or [])])[:120])
check("diff: a two-line change never ships the whole 60-line file",
      len(one1.get("rows") or []) < 30, "rows=%d" % len(one1.get("rows") or []))
blank_change = E.rows("first\n\nlast\n", "first\nreplacement\nlast\n")
blank_row = next((r for r in blank_change if r.get("t") == "chg"), {})
check("diff rows: a changed blank source line still owns its line number",
      blank_row.get("l") == "" and blank_row.get("has_l") is True
      and blank_row.get("has_r") is True, str(blank_row))
uneven_change = E.rows("before\n", "after one\nafter two\n")
check("diff rows: an unmatched replace row marks its missing side",
      any(r.get("t") == "chg" and r.get("has_l") is False and r.get("has_r") is True
          for r in uneven_change), str(uneven_change))

# --- 3. the tool result carries the ref ----------------------------------------
j = T._journal(KEY, f, "a\n", "a\nb\n", "modified")
check("_journal: returns the recorded entry (ts + counts)",
      isinstance(j, dict) and j.get("ok") and j.get("ts"), str(j)[:160])
res = T._with_edit({"ok": True}, j)
check("_with_edit: attaches data.edit {ts, add, del, action}",
      isinstance(res.get("data"), dict) and res["data"]["edit"]["ts"] == j["ts"],
      str(res)[:160])
check("_with_edit: no edit recorded -> no data key (never an empty payload)",
      "data" not in T._with_edit({"ok": True}, {"ok": False, "reason": "no change"}))
check("_edit_ref: unknown input is None, never a crash", T._edit_ref(None) is None)

# --- 4. the WebUI: one renderer, one rail -------------------------------------
ui = _read_spa(REPO)


def body_of(fn, span=1400):
    i = ui.find("function " + fn)
    return ui[i:i + span] if i >= 0 else ""


show = body_of("showDiff")
git = body_of("gitShowDiff", 900)
check("ui: the journal diff opens the ONE renderer", "_openDiffView({" in show)
check("ui: the git diff opens the SAME renderer", "_openDiffView({" in git)
check("ui: gitShowDiff no longer hand-builds diffrows (no second renderer)",
      "diffrow r-" not in git and "diffhead" not in git)
check("ui: showDiff passes the card's own ts",
      "&ts=" in show and "at != null" in show)
check("ui: the card reads data.edit and passes its ts",
      "function _editRef(data)" in ui and "showDiff(_fp, _er && _er.ts)" in ui)
check("ui: the stat click reads the ts the result painted",
      "st.dataset.ts" in ui and "showDiff(path, st.dataset.ts" in ui)
check("ui: one row renderer exists", "function _diffRowsHtml(rows)" in ui
      and ui.count("function _diffRowsHtml") == 1)
check("ui: the rail draws a thumb", '<b class="dm-thumb">' in ui and ".dm-thumb" in ui)
rail = body_of("_buildDiffMap", 7000)
check("ui: the thumb height is viewport-based, not derived from visible rows",
      "const thumbHeight =" in rail and "thumb.style.height = thumbHeight + \"%\";" in rail
      and "const bottom = 100 * Math.max(" not in rail)
check("ui: each diff side has a dedicated line-number gutter",
      ".dnum" in ui and ".diffrow.r-add > .dr" in ui
      and "oldLine" in body_of("_diffRowsHtml", 2200)
      and "newLine" in body_of("_diffRowsHtml", 2200))
check("ui: diff numbering advances through folded rows and respects missing sides",
      "r.has_l" in body_of("_diffRowsHtml", 2200)
      and "r.has_r" in body_of("_diffRowsHtml", 2200)
      and "r.t === \"skip\"" in body_of("_diffRowsHtml", 2200))
check("ui: the rail paints merged BANDS (add/del/chg), not one tick per row",
      "dm-band b-" in ui and "b-add" in ui and "b-del" in ui and "b-chg" in ui
      and "#diffMap .dm-band" in ui)
check("ui: click AND drag jump (pointer events on the rail)",
      "map.onpointerdown" in ui and "map.onpointermove" in ui and "setPointerCapture" in ui)
# 2026-11-29 (operator: *"i marker sull RH sidebar … l'ultima non è proporzionale al file
# in diff"*): the rail is the FILE's map — each row is placed on an after-side line grid
# where a `skip` row advances by its hidden count, and a click maps back to that grid.
check("ui: the rail maps the FILE, not the rendered pixels (skip rows advance the grid)",
      "let after = 0" in ui and 'if (kind === "skip") after += parseInt(' in ui
      and "const top = 100 * band.start / total;" in ui)
check("ui: the thumb spans the file range on screen, and a click resolves to a row",
      "const view = geo.filter(g => g.px + g.h > body.scrollTop + 1" in ui
      and "body.scrollTop = Math.max(0, hit.px - body.clientHeight * 0.35)" in ui)
check("ui: the bands are painted OVER the thumb (legible)",
      "'<b class=\"dm-thumb\"></b>' + marks.join(\"\")" in ui)
check("ui: the body's native bar is hidden (ONE bar in the diff)",
      "#diffBody::-webkit-scrollbar { width: 0" in ui and "scrollbar-width: none" in ui)
check("ui: the rail never covers the body (a reserved gutter)",
      "#diffWrap" in ui and "padding-right: 14px" in ui)
check("ui: the body is keyboard-scrollable", 'id="diffBody" tabindex="0"' in ui)
check("ui: the map's old 7px overlay is gone", "right: 3px; bottom: 6px" not in ui)

# --- 5. the HTTP handler forwards `ts` ----------------------------------------
api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
check("api: /api/edits/diff forwards `ts` to the journal",
      'at=q.get("ts")' in api_src and "&ts=" in ui)

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
