#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the rail's section jumps, and the Agents bar stops carrying dead weight.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""a7231e0c1e17 — the rail's section jumps, and the Agents bar stops carrying dead weight.

Operator, 2026-11-08:
  *"you have to remove what it wrote and model policy … they occupy space, it's not
  clear what all of that stuff. what run does? … first understand the backend functions
  of all the objects related to the buttons/webui then reform accordingly to best"*
  *"the right sidebar in sessions add the icons to open and center all the RH panel
  menus please, in correct separations"*

Pinned here:
  A) the chat rail carries a JUMP list of the Inspector sections, built from the REAL
     sections (order included), one icon each, opening AND centering the section;
  B) it is separated from the object cluster and the view cluster by the rail's own
     hairlines (`tb-sec`), and the open section is marked on the icon;
  C) two sections keep their badged object button instead (no duplicate control);
  D) the Agents toolbar no longer shows a "what it wrote" or a "model policy" text
     button: the ledger rides inside the automation bar, the policy is one named icon
     in the panel's action cluster;
  E) the automation bar is one row and says what the send does.

Deterministic: reads webui/index.html + src/longrun/orbit/web/orbit.html, no browser.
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

HTML = _read_spa(REPO)
ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A: the jump list is built from the real sections ----------------------
check("A1 the rail mounts a jump cluster",
      'id="inspJump"' in HTML and 'class="tb-sec" id="inspJump"' in HTML)
check("A2 it is built from the REAL inspector sections, in their order",
      "function _buildInspJump()" in HTML
      and "_inspSections().forEach(sec => {" in HTML
      and 'document.querySelectorAll("#inspector section[data-insp]")' in HTML)
check("A3 every jump is a named 30px icon that TOGGLES its panel",
      'b.title = "expand or collapse the " + label + " panel";' in HTML
      and 'b.setAttribute("aria-label", "expand or collapse the " + label + " panel")' in HTML
      and "b.onclick = () => { _inspJumpToggle(key); _paintInspJump(); };" in HTML)
check("A4 centering is real (the panel is the scroller, block: center)",
      'sec.scrollIntoView({ block: "center" });   // a7231e0c1e17' in HTML
      and 'block: "nearest"' not in HTML.split("function _railOpenInsp")[1].split("}")[0])
check("A5 the label is READ from the section header, not copied into a second table",
      "function _inspLabel(sec)" in HTML and "hd.firstChild" in HTML)
check("A6 the list follows a drag-reorder instead of keeping a stale order",
      "_applyInspOrder();\n        _buildInspJump();   // a7231e0c1e17" in HTML)
check("A7 the open section is marked from the real class, and lit in CSS",
      '_paintInspJump();   // a7231e0c1e17' in HTML
      and 'const on = !!(sec && sec.classList.contains("insp-open"));' in HTML
      and "#toolsBar #inspJump button.is-current," in HTML
      and "#toolsBar #inspJumpRuntime button.is-current { color: var(--acc); }" in HTML)

# ---- B: correct separations, no duplicate control --------------------------
check("B1 one group per job: runtime | objects | panel jumps | chat",
      # 2026-11-14 (operator): *"shift the group relevant to chat session … move all
      # that group below. terminal and feed group just above then the other"* — the
      # chat group moved to the BOTTOM (nearest the composer, where it is used), so
      # the order this pin asserts changed; each group still owns one job.
      # 2026-11-21 (operator): *"the feed and terminal icon in the sidebar shall be placed
      # on the very top of the sidebar"* — the runtime group is now FIRST.
      # 2026-12-10 (operator: "is the order and grouping weird? propose and fix"):
      # chat moved ABOVE the jumps — on a short screen the bottom scrolls off
      # first, and chat controls are touched while writing. Order now:
      # runtime | objects | chat | panel jumps.
      HTML.count('<div class="tb-sec"') >= 4
      and HTML.index('id="inspJumpRuntime"') < HTML.index('id="chatViewSec"')
      and HTML.index('id="chatViewSec"') < HTML.index('id="inspJump"'))
check("B2 the sections that already own a badged object button are not repeated",
      'const INSP_JUMP_SKIP = ["approvals", "files"];' in HTML
      and 'if (!key || INSP_JUMP_SKIP.indexOf(key) >= 0) return;' in HTML)

# ---- C: the Agents toolbar loses the two text buttons ----------------------
check("C1 'what it wrote' is gone from the toolbar",
      'id="lraRepBtn"' not in ORBIT)
check("C2 the ledger is still reachable: the ✨ loads it with the bar",
      'id="lraRep"' in ORBIT and "this.loadReport(true);   // a7231e0c1e17" in ORBIT)
check("C3 an empty ledger costs no row",
      'if (!runs.length) box.style.display = "none";   // a7231e0c1e17' in ORBIT
      and "no automation recorded yet" not in ORBIT)
check("C4 'model policy' is no longer a text button",
      ">⚙ model policy</button>" not in ORBIT)
check("C5 it is one named icon in the panel's own action cluster",
      'id="agPolicy"' in ORBIT
      and ORBIT.index('id="agPolicy"') < ORBIT.index('id="rzReset"')
      and 'aria-label="apply the team model policy to the agents in scope">⚙</button>' in ORBIT)
check("C6 the policy itself is still the server's (no second rule in the browser)",
      '"/api/teams/" + encodeURIComponent(tid) + "/models"' in ORBIT
      and 'this.api.post("/api/agents"' not in ORBIT.split("async applyModelPolicy(){")[1].split("/* 9f016c066b20:")[0])

# ---- D: the bar is one row and says what "send" does -----------------------
bar = ORBIT[ORBIT.index('id="lraAutoBar"'):ORBIT.index('id="agAddBar"')]
check("D1 the bar is a single row: no block children of its own",
      bar.count("flex-basis:100%") == 1)   # only the ledger container
check("D2 the send button explains the effect and the cost",
      'id="lraAutoRun" title="send this instruction to Architect:' in ORBIT
      and "its own session is wiped" in ORBIT)
check("D3 cancel is one named icon, not a word",
      'id="lraAutoCancel" type="button" title="close this bar' in ORBIT
      and 'aria-label="close the automation bar">✕</button>' in ORBIT)
check("D4 the actor is still named (the ✨ has no text of its own)",
      ">automate with Architect</span>" in ORBIT)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
