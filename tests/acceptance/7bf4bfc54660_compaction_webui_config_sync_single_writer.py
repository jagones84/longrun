#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (compaction webui config sync single writer) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""7bf4bfc54660 — compaction webui config sync single writer

WHY: Settings (overlay/effective) and the raw file editor (shipped) showed
different numbers, and the legacy POST /api/compaction/policy silently
dropped summarizer.*/overflow_note intent while its GET hid those keys.
Measured 2026-12-12: GET returned 3 keys; POST ignored input_max_chars=9999
and overflow_note=False; a shipped edit was shadowed by the overlay.

Run: python3 tests/acceptance/7bf4bfc54660_compaction_webui_config_sync_single_writer.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-cmpsync-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
SHIPPED = ("compaction:\n  trigger_pct: 70\n  target_pct: 30\n  keep_recent: 4\n"
           "  overflow_note: true\n  summarizer:\n    mode: llm\n"
           "    input_max_chars: 40000\n    output_max_chars: 6000\n"
           "    max_parts: 24\n    instruction: Summarize.\n")
MAIN = os.path.join(TMP, "compaction.yaml")
with open(MAIN, "w", encoding="utf-8") as f:
    f.write(SHIPPED)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import compaction_config as cc  # noqa: E402
from longrun.core import settings as st  # noqa: E402
from longrun.core import httpapi  # noqa: E402
from longrun.core import configfiles  # noqa: E402

REAL = (cc._PATH, cc._LOCAL_PATH, st.CONFIG_DIR, configfiles.CONFIG_DIR)
cc._PATH, cc._LOCAL_PATH, st.CONFIG_DIR, configfiles.CONFIG_DIR = (
    MAIN, os.path.join(TMP, "compaction.local.yaml"), TMP, TMP)
cc.reset_cache()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


try:
    pol = httpapi.compaction_policy()
    check("GET returns the FULL policy, not 3 keys",
          isinstance(pol.get("summarizer"), dict) and "overflow_note" in pol,
          sorted(pol.keys()))

    res = httpapi.set_compaction_policy(
        {"trigger_pct": 50, "target_pct": 30, "keep_recent": 14,
         "summarizer": {"input_max_chars": 9999}, "overflow_note": False})
    cur = cc.load(force=True)
    check("POST persists summarizer intent (was silently dropped)",
          cur["summarizer"]["input_max_chars"] == 9999
          and res["summarizer"]["input_max_chars"] == 9999, cur["summarizer"])
    check("POST persists overflow_note intent (was silently dropped)",
          cur["overflow_note"] is False
          and res["overflow_note"] is False, cur.get("overflow_note"))
    check("POST persists the 3 legacy keys",
          (cur["trigger_pct"], cur["target_pct"], cur["keep_recent"]) == (50, 30, 14),
          (cur["trigger_pct"], cur["target_pct"], cur["keep_recent"]))
    check("shipped file untouched (overlay is the writer)",
          open(MAIN, encoding="utf-8").read() == SHIPPED)

    res = httpapi.set_compaction_policy(
        {"trigger_pct": 55, "target_pct": 30, "keep_recent": 5})
    check("legacy 3-key POST still works",
          res["trigger_pct"] == 55.0 and res["keep_recent"] == 5, res)
    check("legacy POST keeps the summarizer saved before",
          cc.load(force=True)["summarizer"]["input_max_chars"] == 9999)

    bad = httpapi.set_compaction_policy({"trigger_pct": 50, "target_pct": 55})
    check("target >= trigger is rejected, never stored",
          "error" in bad and cc.load(force=True)["target_pct"] == 30, bad)

    eff = configfiles.effective_file("compaction.yaml")
    check("file GET names the winning overlay file",
          eff.get("overlay_name") == "compaction.local.yaml"
          and eff.get("overlay_present") is True, eff.get("overlay_name"))
finally:
    cc._PATH, cc._LOCAL_PATH, st.CONFIG_DIR, configfiles.CONFIG_DIR = REAL
    cc.reset_cache()

api = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
           encoding="utf-8").read()
check("one writer: legacy POST funnels through settings.update",
      "_settings.update" in api.split("def set_compaction_policy(")[1].split(
          "def context_usage(")[0])
arch = open(os.path.join(REPO, "src", "longrun", "agent", "architect.py"),
            encoding="utf-8").read()
check("architect forwards top-level keys (overflow_note)",
      "top_patch" in arch)
ui = open(os.path.join(REPO, "webui", "assets", "app", "12-settings.js"),
          encoding="utf-8").read()
check("overlay banner jumps to the winning file",
      "_cfgOpenOverlay" in ui and "data-open-overlay" in ui)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
