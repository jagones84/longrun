#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the floating Jobs window drags FULLY free.) — pins wording/structure/call-shape in webui/17-settings-window.js, webui/23-layout-boot.js; drift reddens it with the behaviour intact
"""b966ea4a338e — the floating Jobs window drags FULLY free.

Operator (2026-12-10): the floating Jobs pane felt pinned — it could never
leave the viewport, not even tucked to an edge. It shall go anywhere (top
edge, corners, mostly off screen) and stay there across reloads; only a grab
strip stays in view so it can never be lost.

Contract:
  A) the panel drag passes free:true to the shared mover;
  B) free mode clamps to a 48px grab strip, not full containment;
  C) open + viewport-resize restore through the same grab-strip clamp (a
     tucked window survives a reload, never yanked back);
  D) default (non-free) windows keep the old full-containment clamp.

Deterministic, offline: static pins on webui/assets/app/23-layout-boot.js
and webui/assets/app/17-settings-window.js.
Run: python3 tests/acceptance/b966ea4a338e_floating_jobs_window_drags_fully_free_with_only_a_grab_strip_kept_in_view.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:240]) if detail and not ok else ""))


with open(os.path.join(REPO, "webui", "assets", "app", "23-layout-boot.js"),
          encoding="utf-8") as f:
    BOOT = f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "17-settings-window.js"),
          encoding="utf-8") as f:
    SETW = f.read()

check("A1 the floating panel drag opts into free mode",
      re.search(r'dragify\(head,\s*el,\s*"sf_panel_geo",\s*\{[^}]*free:\s*true',
                BOOT) is not None)
check("B1 free mode keeps a grab strip, not the whole box",
      "GRAB - w" in SETW and "vw - GRAB" in SETW
      and "GRAB - h" in SETW and "vh - GRAB" in SETW)
check("B2 the grab strip is 48px",
      re.search(r"GRAB\s*=\s*48", SETW) is not None)
check("C1 a shared grab-strip clamp exists and the open path uses it",
      "function _dpFreeClamp" in BOOT and "_dpFreeClamp(left, top, w, h, vw, vh)" in BOOT)
check("C2 the viewport-resize pull-back uses it too (tucked survives resize)",
      "_dpFreeClamp(curL, curT, w, h, vw, vh)" in BOOT)
check("D1 plain windows still clamp fully inside (no free opt-in)",
      "Math.max(0, Math.min(l0 + (ev.clientX - x0) / z, Math.max(0, vw - w)))" in SETW
      and "Math.max(0, Math.min(t0 + (ev.clientY - y0) / z, Math.max(0, vh - h)))" in SETW)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
