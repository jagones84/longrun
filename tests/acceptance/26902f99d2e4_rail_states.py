#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the rail shows the two pending states, from real endpoints only.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""26902f99d2e4 — the rail shows the two pending states, from real endpoints only.

Source (operator, 2026-11-03): "if any other function in the sidebar suggest them ...
ok procedi".

Two questions the operator answered by hunting through panels, now one click:
  * WHAT DID THE AGENT CHANGE? — `GET /api/edits?session=<sid>` (the same call the
    Workspace card already makes);
  * WHAT IS BLOCKING A RUN? — `GET /api/approvals?status=pending` (the same call the
    inspector header already makes).

Contract:
  A) both controls live in the rail's session cluster, icon-only, named;
  B) each carries ONE count chip, hidden at zero (a state is a chip, not a word);
  C) the counts come from those endpoints — no new route, no stub, no mirror;
  D) the number is also in the control's accessible name;
  E) clicking focuses the surface that owns the data (workspace changes / approvals),
     opening the drawer on a narrow viewport instead of doing nothing; a RE-click
     collapses the section it opened (2026-11-15).

Deterministic: static contract on webui/index.html. No server, no model, no net.
Run: python3 tests/acceptance/26902f99d2e4_rail_states.py
"""
import os
import re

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

UI = os.path.join(REPO, "webui", "index.html")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ui = _read_spa(REPO)
RAIL = ui[ui.find('<aside id="toolsBar"'):ui.find("</aside>", ui.find('<aside id="toolsBar"'))]
MID = RAIL[RAIL.find('class="tb-mid"'):RAIL.find('class="tb-foot"')]


def block(marker):
    at = ui.find(marker)
    if at < 0:
        return ""
    start = ui.rfind("<button", 0, at)
    stop = ui.find("</button>", at)
    return ui[start:stop + 8]


CHANGES = block('id="editsBtn"')
APPR = block('id="apprBtn"')

# ---------------- A: both controls, in the rail, icon-only, named ----------------
check("A1 the changes control is a rail button in the session cluster",
      'id="editsBtn"' in MID and 'class="ghost"' in CHANGES)
check("A2 the approvals control is a rail button in the session cluster",
      'id="apprBtn"' in MID and 'class="ghost"' in APPR)
check("A3 both are icon-only (one 17px SVG, no text)",
      all("<svg" in b and not re.search(r"</svg>[^<\s]", b) for b in (CHANGES, APPR)))
check("A4 both wear the rail's stroke recipe",
      all('width="17" height="17"' in b and 'viewBox="0 0 24 24"' in b
          and 'stroke-width="1.8"' in b for b in (CHANGES, APPR)))
check("A5 both are named (title + aria-label) and their glyph is decorative",
      all('aria-label="' in b and "title=" in b and 'aria-hidden="true"><' in b
          for b in (CHANGES, APPR)))

# ---------------- B: one count chip each, hidden at zero ----------------
check("B1 each control carries exactly one .tb-badge, hidden by default",
      CHANGES.count('class="tb-badge"') == 1 and 'hidden' in CHANGES
      and APPR.count('class="tb-badge"') == 1 and 'hidden' in APPR)
check("B2 the chip is styled once, on the rail, not per button",
      ui.count("#toolsBar .tb-badge {") == 1
      and "#toolsBar .tb-badge[hidden] { display: none; }" in ui)

# ---------------- C: the counts come from the REAL endpoints ----------------
check("C1 approvals count is painted from the pending queue",
      # 2026-12-13: one fetch, pending split client-side (pend.length) — the
      # badge still counts the QUEUE, not the whole inbox.
      '_setRailBadge("apprBtn", pend.length);' in ui
      and '"/api/approvals?limit=200"' in ui)
check("C2 changes count is painted from the session's own edit list",
      '_setRailBadge("editsBtn", files.length);' in ui
      and ' _setRailBadge("editsBtn", ((_editsBase' in ui
      and '"/api/edits?session="' in ui)
check("C3 no new backend route was invented for the rail",
      "/api/rail" not in ui)
check("C4 the setter is called with the BUTTON id, never with the chip id",
      # the first draft passed `editsBtnBadge` (the span), so the setter looked for a
      # badge INSIDE the badge and silently painted nothing — caught on the live page.
      '_setRailBadge("editsBtnBadge"' not in ui
      and '_setRailBadge("apprBtnBadge"' not in ui)

# ---------------- D: the number reaches the accessible name ----------------
SETTER = ui[ui.find("function _setRailBadge"):]
SETTER = SETTER[:SETTER.find("\n}\n")]
check("D1 the setter writes the count into aria-label and collapses the chip at 0",
      # 2026-11-07: the comma form replaced "(N pending)" — axe's
      # label-content-name-mismatch strips parenthetical text before comparing, so the
      # badge (visible "5") was not found in the name and the button failed live.
      'btn.dataset.label' in SETTER and 'chip.hidden = !n' in SETTER
      and '", " + n + " pending"' in SETTER, SETTER[:120])

# ---------------- E: the click lands on the surface that owns the data ----------------
OC = ui[ui.find("function openChanges"):]
OC = OC[:OC.find("\n}\n")]
OA = ui[ui.find("function openApprovals"):]
OA = OA[:OA.find("\n}\n")]
HELP = ui[ui.find("function _railToggleInsp"):]
HELP = HELP[:HELP.find("\n}\n")]
check("E1 changes opens the changes section and reloads the list",
      # the section KEY is `files` — its header WORD is "Workspace". The first draft
      # opened `data-insp="workspace"`, which does not exist, so the list was fetched
      # and never shown (caught live: sectionOpen false while 4 rows existed).
      # 2026-11-15: the open goes through `_railToggleInsp`, so a re-click collapses
      # (operator: "when re-clicked shall collapse their objects in RH panel").
      '_railToggleInsp("files")' in OC and "loadEdits()" in OC)
check("E2 approvals opens the approvals section and reloads the queue",
      '_railToggleInsp("approvals")' in OA and "loadApprovals()" in OA)
check("E2b a re-click collapses instead of re-opening the same section",
      '_inspJumpToggle(name); return false' in HELP and "_railOpenInsp(name)" in HELP
      and "body.hidden" in HELP, HELP[:160])
check("E3 on a narrow viewport the click opens the drawer (never a no-op)",
      "_toggleMobileDrawer(\"right\")" in ui[ui.find("function _railOpenInsp"):])
# 2026-11-15 (operator): "the collapse all groups icon just above the expand or
# collapse plan one in the sidebar" — the builder guarantees the order on every build.
BJ = ui[ui.find("function _buildInspJump"):]
BJ = BJ[:BJ.find("\n}\n\n")] if "\n}\n\n" in BJ else BJ
check("E4 the fold-all icon is inserted immediately ABOVE the plan toggle",
      'querySelector(\'[data-call="toggleGroups"]\')' in BJ
      and "host.insertBefore(groups, b)" in BJ, BJ[-220:])

print("---")
ok = sum(results)
print("\nv780: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
