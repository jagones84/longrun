#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (rail justification, diagnostics self-panel fix, 12 themes.) — pins wording/structure/call-shape in core, src/longrun/core; drift reddens it with the behaviour intact
"""2c0ac562ef3e — rail justification, diagnostics self-panel fix, 12 themes.

WHY: (1) rail rows with "2%" vs "20%" / "4h" vs "20h" started the ctx ring at a
different x per row (variable-width number + age). (2) the Diagnostics card for a
stale build showed "Open Diagnostics" which re-opened the same panel (dead
button) and "File: config/tools.py" for a repo-relative source path. (3) sand
read grey-beige, celestial/sakura washed out; operator asked for darker pastel
versions + three new impeccable-inspired themes.

Run: python3 tests/acceptance/2c0ac562ef3e_rail_pct_age_fixed_columns_diagnostics_self_panel_restart_action_with_severity_groups_twelve_themes_with_deepened_sand_celestial_sakura_and_kinpaku_instrument_verdigris.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as _f:
        return _f.read()


SESS = _read("webui", "assets", "app", "09-sessions.js")
BOOT = _read("webui", "assets", "app", "23-layout-boot.js")
_THEME_IDS = ("indigo", "dark", "midnight", "forest", "sand", "sepia",
               "celestial", "sakura", "haze", "kinpaku", "instrument",
               "verdigris")
SETW = _read("webui", "assets", "app", "17-settings-window.js")
CSS = _read("webui", "assets", "app.css")
ORBIT = _read("webui", "assets", "orbit", "orbit.css")
DIAG = _read("src", "longrun", "core", "diagnostics.py")

# --- R: rail justification (pct + age fixed columns) -------------------------
# INTENT CHANGE 2026-12-10 (operator: columns glued to the edge, no air):
# R1 the NBSP two-digit pad is GONE — the number is left-aligned in its box
# and hugs the ring, so a leading space would only push digits away again.
# R3 the box is min-width 4ch (fits 0-99%) and LEFT-aligned; the BOX holds the
# ring column, not the pad. R4 the age is a fixed 24px box at 2px from the
# row edge (was min-width 3ch, then 30px; same column, exact px).
check("R1 pct is rendered bare, no NBSP pad (INTENT CHANGE 2026-12-10: left-aligned number hugs the ring)",
      '.padStart(2, "\\u00a0")' not in SESS
      and 'String(Math.round(pct)) + "%' in SESS)
check("R2 short ages are NBSP-padded",
      'return "\\u00a0" + raw' in SESS)
check("R3 the pct number is a fixed LEFT-aligned tabular box (INTENT CHANGE 2026-12-10: 4ch box, left hugs ring)",
      "min-width: 4ch" in CSS and ".sess-ctx .pill.meter b" in CSS
      and "font-variant-numeric: tabular-nums" in CSS
      and "min-width: 4ch; text-align: left;" in CSS)
check("R4 the age is a fixed right-aligned tabular box at the edge (INTENT CHANGE 2026-12-10: 24px box)",
      ".sess .n { margin-left: auto" in CSS
      and "display: inline-block; width: 24px; text-align: right;" in CSS)

# --- D: diagnostics ----------------------------------------------------------
check("D1 no dead self-open: stale-build card copies the restart command",
      'panelCat !== "diagnostics"' in SETW
      and "Copy restart command" in SETW
      and "systemctl --user restart longrun" in SETW
      and '"Open " + panelLabel(panelCat)' in SETW)
check("D2 repo-relative freshness file is not prefixed with config/",
      'startsWith("service:")' in SETW)
check("D3 errors/warnings/info are sorted and grouped, never mixed",
      "diag-group" in SETW and "Errors — fix first" in SETW
      and "sorted(" in DIAG and "_SEVERITY_ORDER" in DIAG)
check("D4 the panel allow-list covers every Settings category",
      all(s in DIAG for s in ('"orchestrate"', '"permissions"', '"connectors"',
                              '"commands"', '"webhooks"', '"market"')))
check("D5 CLI verbs exist for both reports",
      "def cmd_diagnostics" in _read("src", "longrun", "core", "forge.py")
      and "def cmd_health" in _read("src", "longrun", "core", "forge.py"))

# --- T: twelve themes ---------------------------------------------------------
check("T1 twelve theme ids in the registry",
      all(s in SETW for s in ('id: "kinpaku"', 'id: "instrument"',
                              'id: "verdigris"'))
      and SETW.count('{ id: "') == 12, str(SETW.count('{ id: "')))
check("T2 eleven token blocks in app.css (graphite lives in :root)",
      all('html[data-theme="%s"]' % t in CSS
          for t in _THEME_IDS if t != "indigo"),
      str(CSS.count('html[data-theme="')))
check("T3 sand/celestial/sakura deepened to darker pastels",
      "--bg: #c9b68f" in CSS and "--bg: #bccfe6" in CSS
      and "--bg: #dfbcca" in CSS
      and "--bg: #d9d1c0" not in CSS and "--bg: #dfe6ef" not in CSS
      and "--bg: #ece0e3" not in CSS)
check("T4 Bridge mirrors the eleven non-graphite themes",
      all('html[data-theme="%s"]' % t in ORBIT
          for t in _THEME_IDS if t != "indigo"),
      str(ORBIT.count('html[data-theme="')))
check("T5 four light themes (sand, celestial, sakura, kinpaku)",
      CSS.count("color-scheme: light") == 4,
      str(CSS.count("color-scheme: light")))
check("T6 impeccable provenance is recorded",
      "kinpaku-tokens.css" in CSS)

# --- S: agent scratch is one collapsed bucket, never a fake project ------------
# 2026-12-10: the committed scratch bucket drew twice (generic project loop did
# not skip it) and the funnel knew nothing of it. These pin the repair.
check("S1 scratch is recognised by path suffix, never a hardcoded user",
      "function _isScratchWs" in SESS and "/.longrun/workspaces/" in SESS)
check("S2 the generic project loop skips the scratch bucket",
      'if (k === "__scratch__") return;' in SESS)
check("S3 the bucket rides after the projects as Agent scratch",
      'name: "Agent scratch"' in SESS and "symbol: \"◧\"" in SESS)
check("S4 the funnel offers ONE scratch row, never per-path rows",
      '"__scratch__"' in BOOT and "Agent scratch (" in BOOT)
check("S5 the scratch helper is exported and imported, not a dead local",
      "_isScratchWs," in SESS and "_isScratchWs," in BOOT)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
