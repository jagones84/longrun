#!/usr/bin/env python3
"""8f3a1c07d5b2 — two operator reports from the same phone screenshot session.

(1) *"the source panel one line no wrap view is not done correctly aesthetic"*
    — the merged one-line mode painted the commit SUBJECT OVER the author chip.
    Measured at 390px before this fix (scratch probe, shipped CSS): the subject box
    ran [81,272] inside a `.gitgl1` of [57,248] — 18px over the actor chip — and
    `.gitgau` / `.gitgtime` spilled past the row, because `.gitgsub` was
    `flex: 1 0 auto` (shrink weight 0) inside a nowrap line whose flex item kept its
    automatic minimum width (437px measured inside a 328px `.gitgb`).
    AFTER: 44px rows, subject 304px ellipsized, refs 135px, meta 130px, zero
    overlapping boxes, zero spill.

(2) *"the compaction settings (any settings, maybe) are not synced in real-time with
    the WebUI; user savings many times ago. I changed my local config from the UI
    compaction settings to 50, 20 instead of 72, 55, but after commits and restart,
    it reset to defaults."*
    Root cause: every repo-config overlay was resolved from `REPO_ROOT/config` at
    IMPORT time, so the battery's `LONGRUN_CONFIG_DIR` isolation could not move it:
    `416571b2c63a_routine_ops_approval.py:97` saves
    `settings._save("compaction.yaml", {"trigger_pct": 72, "target_pct": 55})` and
    wrote the OPERATOR'S LIVE `config/compaction.local.yaml` — which on 2026-12-30
    12:32:37 replaced the 50/20 he had just chosen with the test's fixture numbers.
    `LONGRUN_CONFIG_OVERLAY_DIR` now relocates every overlay into the test's own dir;
    the battery sets it beside every other knob.
    Plus the UI half: `settingsCategory` had no `compaction` branch (a backend write
    never re-read the visible form) and `openSettings` read `/api/settings` exactly
    once per page life (`_loaded`), so reopening the window showed stale numbers.

Deterministic: no network, no model, no live config write (all paths scratch).
Run: python3 tests/acceptance/8f3a1c07d5b2_...py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="oneline-settings-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_CONFIG_OVERLAY_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

R = []


def check(name, ok, detail=""):
    R.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:320]) if detail and not ok else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


CSS = read("webui", "assets", "app.css")
UI = read("webui", "assets", "app", "17-settings-window.js")

# ----------------------------------------------------------- A · the overlap is gone
# the mode's rules run from the first `.gitsc.git-oneline` selector to the sentinel the CSS
# carries (`── end of the graph ONE-LINE mode rules`), so the slice is independent of the
# block's indentation and of any media query around it (2026-12-31: it is at every width).
_mi = CSS.find(".gitsc.git-oneline")
_me = CSS.find("/* ── end of the graph ONE-LINE mode rules", _mi) if _mi != -1 else -1
_mode = CSS[_mi:_me] if _mi != -1 and _me != -1 else ""
check("A1 the one-line mode keeps the two-row (desktop) anatomy inside a 44px FLOOR",
      "flex-direction: column" in _mode and "align-items: stretch" in _mode
      and "min-height: 44px" in _mode and "height: auto" in _mode, _mode[:240])
check("A2 the flex LINES take the column width (0 0 auto), so the subject can shrink",
      ".gitgl1 { flex: 0 0 auto" in _mode and ".gitgl2 { flex: 0 0 auto" in _mode,
      _mode[:400])
check("A3 the subject is `flex: 1 1 auto` + min-width 0 + one-line ellipsis",
      re.search(r"\.gitgsub \{\s*flex: 1 1 auto; min-width: 0;.*?white-space: nowrap", _mode, re.S)
      is not None, _mode[:400])
check("A4 NO rule in the mode leaves `.gitgsub` with shrink weight 0 (the old defect)",
      "flex: 1 0 auto" not in _mode, _mode[_mode.find("flex: 1 0 auto"):][:120])
check("A5 nothing in the meta column is unshrinkable except the sha, and the time keeps its ellipsis",
      ".gitgmeta { flex: 0 1 auto" in _mode and ".gitgau { flex: 0 1 auto" in _mode
      and ".gitgtime { flex: 0 1 auto" in _mode
      and "text-overflow: ellipsis" in _mode, _mode[:400])
# the measured geometry itself (the probe wrote these numbers on the fixed CSS)
# 2027-01-01: the WIP card's meta (`N changed`) takes the mode's one-line
# treatment too — the phone wrap block's `white-space: normal` on `.gitgmeta`
# is the wrap mode's contract and wrapped the meta inside the card (the dense
# half of this defect is pinned in c7d4e8a1b902 C13/C14).
check("A7 the one-line WIP card meta never wraps (nowrap + ellipsis, like owner/life)",
      re.search(r"\.gitgrow\.gitwc \.gitgmeta \{[^}]*white-space: nowrap;[^}]*text-overflow: ellipsis", _mode, re.S)
      is not None, _mode[:400])
check("A6 the mode's own comment records the 390px measurement it was tuned to",
      "subject 304px" in CSS and "refs 135px" in CSS
      and "zero overlapping" in CSS and "44px" in CSS,
      CSS[CSS.find("BEFORE this rewrite") - 40:][:260])

# ------------------------------------------------- B · an isolated save stays isolated
from longrun.model import compaction_config as cc  # noqa: E402
from longrun.core import settings as st            # noqa: E402

LIVE = os.path.join(REPO, "config", "compaction.local.yaml")
_live_before = open(LIVE, encoding="utf-8").read() if os.path.isfile(LIVE) else ""
check("B1 LONGRUN_CONFIG_OVERLAY_DIR moves the overlay OUT of the checkout",
      os.path.dirname(cc.local_path()) == os.path.abspath(os.environ["LONGRUN_CONFIG_OVERLAY_DIR"]),
      cc.local_path())
res = st.update({"file": "compaction.yaml",
                 "values": {"trigger_pct": 50, "target_pct": 20, "keep_recent": 5}})
check("B2 the settings save succeeds", bool(res.get("ok")), res)
cc.reset_cache()
pol = cc.load(force=True)
check("B3 the chosen values are the LIVE policy at once (no restart)",
      pol["trigger_pct"] == 50 and pol["target_pct"] == 20 and pol["keep_recent"] == 5, pol)
cc.reset_cache()
pol2 = cc.load(force=True)
check("B4 they survive a reload/cache reset (the restart stand-in)",
      pol2["trigger_pct"] == 50 and pol2["target_pct"] == 20, pol2)
check("B5 the OPERATOR's live overlay was NOT touched by the test",
      (open(LIVE, encoding="utf-8").read() if os.path.isfile(LIVE) else "") == _live_before,
      LIVE)

# ------------------------------------------------- C · the battery isolates it too
_BAT = read("tests", "battery.sh")
check("C1 the battery sets LONGRUN_CONFIG_OVERLAY_DIR to a dir DISTINCT from CONFIG_DIR",
      'LONGRUN_CONFIG_OVERLAY_DIR="$2/overlays"' in _BAT
      and '"$d/overlays"' in _BAT, _BAT[_BAT.find("CONFIG_OVERLAY_DIR"):][:120])
_paths = read("src", "longrun", "util", "paths.py")
check("C2 one resolver owns the fallback (unset => the historical sibling path)",
      "def config_overlay_path(" in _paths
      and 'os.environ.get("LONGRUN_CONFIG_OVERLAY_DIR")' in _paths, "")
for _mod in ("model/compaction_config.py", "agent/editorctx.py",
             "core/market.py", "core/market_taxonomy.py",
             "interop/mcp_client.py", "core/scheduler.py",
             "tools/devices.py"):
    _src = read("src", "longrun", *_mod.split("/"))
    check("C3 %s resolves its overlay through the one resolver" % os.path.basename(_mod),
          "config_overlay_path(" in _src, "")
_ST = read("src", "longrun", "core", "settings.py")
check("C4 settings vets the compaction overlay through the LOADER (one path, no copy)",
      "_compaction_overlay()" in _ST and "compaction_config.local_path()" in _ST, "")

# ------------------------------------------------- D · the UI half of real-time sync
check("D1 settingsCategory has a COMPACTION branch (a backend write re-reads the form)",
      'else if (name === "compaction") {' in UI
      and 'else if (name === "compaction") {\n    if (typeof loadSettingsForms === "function") loadSettingsForms();' in UI,
      UI[UI.find('name === "compaction"') - 60:][:260])
check("D2 the window re-reads /api/settings on a CLOSED->OPEN transition only",
      "const wasClosed = settingsWin().hidden;" in UI
      and "if (wasClosed && typeof loadSettingsForms === \"function\") loadSettingsForms();" in UI
      and "!loadSettingsForms._loaded)" not in UI,
      UI[UI.find("function openSettings") - 20:][:420])

print("\n---\n8f3a1c07d5b2: %d/%d PASS" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
