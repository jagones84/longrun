#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (New-session dialog opacity, workspace auto-creation, CoT collapse (JAG-429).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""7d0417e3b288 — New-session dialog opacity, workspace auto-creation, CoT collapse (JAG-429).

Three user-reported issues, pinned as static guards:

  1. the New-session dialog was translucent (its `.card` background showed through);
     it must paint an OPAQUE background.
  2. naming a not-yet-existing workspace refused with "no such folder"; naming a
     folder expresses the intent to use it, so it must be CREATED (`mkdir -p`),
     including missing parents.
  3. the chat rail has ONE toggle per job (d2e58ffba442): a single fold control opens and
     closes the task/free-thread groups, and the eye toggles the chain-of-thought
     blocks. Collapsing groups no longer hides the reasoning — the eye owns that,
     so neither control acts behind the other's back.

Deterministic (no model, no network).

Run: python3 tests/acceptance/7d0417e3b288_new_session_and_cot.py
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



def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


HTML = _read_spa(REPO)
RULES = _read("src", "longrun", "memory", "rules.py")
HTTPAPI = _read("src", "longrun", "core", "httpapi.py")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def _fn(src, header, stop=None):
    """Slice one function body. `stop` = a terminator line marker (e.g. "\\ndef ");
    when None, treat C-style braces: stop at the header's own `}` or the first `}` line."""
    lines = src[src.index(header):].splitlines()
    if stop is not None:
        body = "\n".join(lines)
        return body[:body.index(stop) + 2]
    out = []
    for i, ln in enumerate(lines):
        out.append(ln)
        if i == 0 and ln.rstrip().endswith("}"):
            break
        if i > 0 and ln.strip() == "}":
            break
    return "\n".join(out)

# --- 1: the New-session dialog is opaque ------------------------------------
dlg = HTML[HTML.index("#newSessDlg {"):]
dlg = dlg[:dlg.index("}")]
check("1a #newSessDlg paints an opaque background",
      re.search(r"background:\s*var\(--menubg\)", dlg) is not None, "")
check("1b the opaque colour var is a solid hex (no alpha)",
      re.search(r"--menubg:\s*#[0-9a-fA-F]{6}\s*;", HTML) is not None, "")

# --- 2: workspace auto-creation ---------------------------------------------
check("2a rules.ensure_dir exists", "def ensure_dir(path):" in RULES, "")
ed = _fn(RULES, "def ensure_dir(path):", stop="\ndef ")
check("2b it creates the folder with parents (makedirs)",
      "os.makedirs(" in ed and "exist_ok=True" in ed, "")
check("2c it returns the abs path only when the dir now exists",
      "os.path.isdir(p)" in ed, "")

nw = HTTPAPI[HTTPAPI.index('if path == "/api/sessions/new":'):]
nw = nw[:nw.index("get_or_create_session")]
check("2d the route tries check_dir FIRST (honour an existing folder)",
      "check_dir(ws)" in nw, "")
check("2e then falls back to ensure_dir (create it) — never refuse silently",
      "ensure_dir(ws)" in nw, "")
check("2f it only errors if creation truly failed",
      "cannot create folder" in nw, "")

# --- 3: one toggle per job (d2e58ffba442) -------------------------------------------
# JAG-431g: the fold toggle cycles _allGroups() (batches + turn groups).
# 2026-12-14 SUPERSEDE (operator: no todo grouping in chat): the foldable
# level is the TRAE-style sequential batch, not the todo section.
check("3a the group selector covers the batches (details.seqgroup)",
      "details.seqgroup" in _fn(HTML, "function _allGroups("), "")
gbody = _fn(HTML, "function toggleGroups(")
check("3b ONE fold control cycles expanded -> batches folded -> turns folded -> expanded",
      "_applyGroupCycle(next)" in gbody and "_groupCycleState(sessionId)" in gbody, "")
check("3c collapsing groups no longer hides the reasoning (the eye owns it)",
      "think" not in gbody, "")
check("3d the two-button pair is gone",
      'data-call="expandAllTodos"' not in HTML
      and 'data-call="collapseAllTodos"' not in HTML, "")
check("3e the toggle paints its glyph from the cycle state",
      'classList.toggle("is-open", gState === 0)' in _fn(HTML, "function _updateTreeTools("), "")
# JAG-513 / d2e58ffba442: the CoT has its own toggle, so the groups can stay open.
tbody = _fn(HTML, "function toggleThoughts(")
check("3f the eye toggles every chain-of-thought block",
      "details.think" in tbody and "d.open = !open" in tbody, "")
check("3g the CoT control is wired in the chat sidebar (one control, not a pair)",
      'data-call="toggleThoughts"' in HTML
      and 'data-call="collapseThoughts"' not in HTML, "")

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
