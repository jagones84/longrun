#!/usr/bin/env python3
"""v1480 — the drawn-icon vocabulary and the full-border status bars.

Two operator-visible chrome fixes, both from the "graphics" round (2026-12-02):

  A. ONE drawn-icon vocabulary. v766 queued the 🧱/🗺/📐/🧩/🔌 chrome group ("an icon
     is not an emoji"); this ships it — a shared `uiIcon(name)` + `iconHTML(v)` in the
     shell normalises BOTH a name and the legacy emoji (the `/` catalogue still arrives
     from the server as emoji) to the SAME inline svg. The five glyphs leave the shell.
  B. The goal / plan status bars drop the one-sided accent bar (craft-floor "refuse")
     for a FULL accent-tinted border; the state keeps travelling on border-color and the
     leading state icon, never on the left edge alone.

Deterministic: static contract on webui/index.html. No server, no model, no net.
Run: python3 tests/acceptance/v1480_ui_icon_and_status_bars.py
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UI = os.path.join(REPO, "webui", "index.html")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


ui = open(UI, encoding="utf-8").read()

# ---------------- A: the shared drawn-icon vocabulary ----------------
check("A1 the icon vocabulary is declared once (UI_ICON + uiIcon + iconHTML)",
      "const UI_ICON = {" in ui
      and 'function uiIcon(name) { return UI_ICON[name] || ""; }' in ui
      and "function iconHTML(v) {" in ui)
check("A2 iconHTML normalises BOTH a name and the legacy emoji to the same svg",
      "const _ICON_EMOJI = {" in ui
      and "const name = UI_ICON[v] ? v : _ICON_EMOJI[v];" in ui)
check("A3 the palette / menus / doc cards use the vocabulary",
      'icon: uiIcon("map")' in ui and 'icon: uiIcon("ruler")' in ui
      and 'icon: uiIcon("box")' in ui and 'icon: uiIcon("puzzle")' in ui
      and 'uiIcon("plug")' in ui
      and 'uiIcon("box") + \' Plugins…' in ui)

# the five chrome glyphs LEFT the shell; 🗺/🧩 survive ONLY in the two event-log lines.
check("A4 the 🧱 📐 🔌 chrome glyphs are gone from the shell",
      "\U0001F9F1" not in ui and "\U0001F4D0" not in ui and "\U0001F50C" not in ui)
check("A5 🗺 and 🧩 survive only as the two event-log lines (content, not chrome)",
      ui.count("\U0001F5FA") == 1 and ui.count("\U0001F9E9") == 1
      and 'push("\U0001F5FA plan updated")' in ui
      and 'push("\U0001F9E9 task graph' in ui)

# ---------------- B: the status bars use a FULL accent border ----------------
check("B1 the goal bar carries a full accent-tinted border, not a one-sided bar",
      "#goalBar { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; padding: 6px 10px;\n"
      "    border: 1px solid color-mix(in srgb, var(--acc) 34%, var(--line)); border-radius: 10px;" in ui)
check("B2 the plan/spec bar matches the goal bar",
      "#docBar { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; padding: 6px 10px;\n"
      "    border: 1px solid color-mix(in srgb, var(--acc) 34%, var(--line)); border-radius: 10px;" in ui)
check("B3 the transcript document card matches too",
      ".docCard { border: 1px solid color-mix(in srgb, var(--acc) 34%, var(--line));" in ui)
check("B4 the state rides on the FULL border, not the left edge",
      "#goalBar.paused { border-color: color-mix(in srgb, var(--warn) 48%, var(--line));" in ui
      and "#docBar.approved { border-color: color-mix(in srgb, var(--ok) 48%, var(--line));" in ui)
check("B5 the old one-sided bar is gone from the three bar rules",
      "#goalBar.paused { border-left-color: var(--warn);" not in ui
      and ".docCard { border: 1px solid var(--line); border-left: 2px solid var(--acc);" not in ui
      and "#docBar.approved { border-left-color: var(--ok);" not in ui)

print("---")
ok = sum(results)
print("\nv1480: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
