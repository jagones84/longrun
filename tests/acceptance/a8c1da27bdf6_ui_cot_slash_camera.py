#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Control/chat UI round: camera, "No team", collapsed CoT, slash anywhere (JAG-513).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a8c1da27bdf6 — Control/chat UI round: camera, "No team", collapsed CoT, slash anywhere (JAG-513).

Four operator-reported behaviours, pinned as static guards (the WebUI is vanilla
JS served by the process, so the contract lives in the source):

  1. Control ▸ AGENTS: clicking another agent MUST NOT move the camera — it only
     selects. The constellation carries the SAME relative viewport over instead of
     re-fitting, and a mode switch (agent ⇄ all) still re-fits.
  1b. the scope filter offers the "No team" bucket the AGENTS table already groups,
     and both the client filter and the server route understand it.
  2. the chain-of-thought is COLLAPSED by default, live included — nothing opens it
     but the user — and the chat sidebar has ONE control that collapses them all.
  3. "/" opens the command/skill menu ANYWHERE in the composer, not only when the
     whole input is a lone `/`, and picking a row replaces just that token.

Deterministic: no model, no network, no browser.
Run: python3 tests/acceptance/a8c1da27bdf6_ui_cot_slash_camera.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)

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
ORBIT = _read_deck(REPO)
OAPI = _read("src", "longrun", "orbit", "api.py")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _fn(src, header, stop=None):
    """Slice one function body (C-style braces), or up to `stop`."""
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


# ------------------------------------------------ 1: select, never re-fit ----
openbody = _fn(ORBIT, "  async open(agent, mode){")
check("A1 selecting a DIFFERENT agent keeps the camera (no re-fit)",
      "_keepCam = true" in openbody and "this.focus.session !== agent.session" in openbody,
      "")
check("A1b a MODE switch (agent <-> all) is different content, so it still re-fits",
      "sameMode" in openbody and "mode === this.mode" in openbody, "")

drawbody = _fn(ORBIT, "    const prevBase = svg.__baseVB;", stop="this._keepCam = false;")
check("A2 the new graph keeps the SAME RELATIVE viewport (camera does not jump)",
      "_keepCam" in drawbody and "vb.w / ob[2]" in drawbody and "vb.h / ob[3]" in drawbody,
      "")
check("A2b the map is built with preserveAspectRatio (stable geometry)",
      'setAttribute("preserveAspectRatio", "xMidYMid meet")' in ORBIT, "")

# --------------------------------------------------------- 1b: No team -------
# f853eef9ef04: the scope select is generated by the shared filter panel, so the bucket is
# declared in the page's team option list instead of inline <option> markup.
check("B1 the scope filter offers a 'No team' bucket",
      'label: "No team"' in ORBIT, "")
check("B2 the client filter understands __none__ (agents without any team)",
      'team === "__none__" ? !((a.teams || []).length)' in ORBIT, "")
check("B3 the server scope understands __none__",
      'if team == "__none__":' in OAPI and 'not (a.get("teams") or [])' in OAPI, "")
check("B4 a team-only action refuses the 'No team' pseudo-scope",
      '"\'No team\' is not a team' in ORBIT, "")

# ------------------------------------------------------- 2: collapsed CoT ----
check("C1 no chain-of-thought block is emitted OPEN",
      'details class="think" open' not in HTML, "")
ensure = _fn(HTML, "function ensureThink() {")
# Re-pointed 2026-11-22: the block still opens COLLAPSED; the live one additionally carries
# `.live` (the pulsing dot), which is the state the round-168 frame keys on.
# Re-pointed 2026-12-13 (operator: one thread style): the markup moved into the
# shared `_proseFold` builder (live/end/persisted/child prose are one row now),
# so ensureThink asserts the BUILDER call — collapsed (no `open>`) and live.
check("C2 a LIVE chain-of-thought is created collapsed",
      '_proseFold("Thought", "", { live: true })' in ensure and " open>" not in ensure, "")
check("C3 ending a CoT (tool card) CLOSES it, never re-opens it",
      'const _t = curThink.querySelector("details"); if (_t) { _t.open = false;' in HTML
      and '_t.classList.remove("live");' in HTML, "")
thead = _fn(HTML, "function toggleThoughts() {")
check("C4 ONE control toggles every CoT (d2e58ffba442: no longer one-way)",
      "details.think" in thead and "d.open = !open" in thead, "")
check("C5 the control is in the chat sidebar (one eye, not a pair)",
      'data-call="toggleThoughts"' in HTML
      and 'data-call="collapseThoughts"' not in HTML, "")
# RH-26: a live CoT keeps the WHOLE thought. It used to drop the head beyond 40000
# chars, so a long monologue started mid-sentence while the persisted block was full.
_wt = _fn(HTML, "function _writeThink() {")
check("C6 the LIVE chain-of-thought is not trimmed (the whole thought is kept)",
      "COT_LIVE_MAX" not in HTML and "slice(-" not in _wt, _wt[-120:])

# ----------------------------------------------------- 3: slash anywhere -----
# The whole function (it has nested blocks, so slice to the next top-level "}").
_i = HTML.index("function skillsAutocomplete() {")
slash = HTML[_i:HTML.index("\n}\n", _i) + 3]
check("D1 the menu no longer requires a LONE '/'",
      '!v.startsWith("/") || v.includes(" ")' not in HTML and "tokenStart" in slash, "")
check("D2 it locates the slash token at the CARET (start of text or after a space)",
      'upto.lastIndexOf(" /")' in slash and "inp.selectionStart" in slash, "")
check("D3 picking a row edits ONLY that token (the rest of the message survives)",
      "const before = v.slice(0, tokenStart), after = v.slice(caret);" in slash, "")
check("D4 the picker inserts through that helper",
      '_apply("/" + s.name + " ");' in slash, "")
check("D5 the '+' ▸ commands path parks the caret after the '/'",
      "setSelectionRange(inp.value.length, inp.value.length)" in HTML, "")

print("---")
ok = sum(results)
print("\nv511: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
