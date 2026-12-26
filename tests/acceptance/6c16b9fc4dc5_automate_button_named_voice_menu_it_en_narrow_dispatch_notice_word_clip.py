#!/usr/bin/env python3
"""6c16b9fc4dc5 — automate button named, voice menu it-en narrow, dispatch notice word clip

WHY (operator 2026-12-10, four reports in one batch):
  1. The Agents-header automate control was a 30px frameless glyph — too small
     to find next to + agent / + team. It is now a NAMED button; the agent/team
     create+edit forms already cover every characteristic (verified, not changed).
  2. Voice `auto` never worked (whisper guesses wrong on short clips, the browser
     recognizer cannot detect at all) — removed; it/en only, locale default.
  3. The lang menu was as wide as its longest option (`auto`); with it/en only
     plus a 50px cap it stays narrow in a scarce composer row.
     2026-12-10 SUPERSEDED by the rail move (operator: it/en above the three
     dots as an icon): the composer select is gone, so the width cap with it —
     the checks below pin the rail popover instead.
  4. The TO BOSS dispatch digest ended mid-word ("raw ca"), reading as a different
     message than the delegated chat. Per-run lines are longest-prose digests by
     intent (JAG-303); the CUT is now at a word boundary with a … marker.

Run: python3 tests/acceptance/6c16b9fc4dc5_automate_button_named_voice_menu_it_en_narrow_dispatch_notice_word_clip.py
"""
import io
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


ORBIT_HTML = _read("src/longrun/orbit/web/orbit.html")
ORBIT_CSS = _read("webui/assets/orbit/orbit.css")
INDEX = _read("webui/index.html")
APP_CSS = _read("webui/assets/app.css")
VOICE = _read("webui/assets/app/07-voice.js")
JOBS = _read("src/longrun/orchestrate/jobs.py")

# 1. automate button: same tag/contract, now named + sibling-sized.
check("automate button tag unchanged (class/id/label)",
      'class="btn gen-only" id="lraAutoBtn"' in ORBIT_HTML
      and 'aria-label="automate team, agent and job setup with Architect"' in ORBIT_HTML)
_seg = ORBIT_HTML.split('id="lraAutoBtn"')[1].split("</button>")[0] \
    if 'id="lraAutoBtn"' in ORBIT_HTML else ""
check("automate button carries a visible label (not icon-only)",
      "<svg" in _seg and "<span>automate</span>" in _seg, _seg[:160])
check("automate button sized like siblings (auto width override)",
      bool(re.search(r"#lraAutoBtn\s*\{[^}]*width\s*:\s*auto", ORBIT_CSS)))
# edit coverage: every agent/team characteristic has a control (unchanged truth).
for fid in ("agNewName", "agNewRole", "agNewTrigger", "tmNewName", "tmNewDesc",
            "tmNewIcon", "tmNewColor"):
    check("create form exposes %s" % fid, 'id="%s"' % fid in ORBIT_HTML)
AGENTS_JS = _read("webui/assets/orbit/03-agents.js")
check("row editor edits name/role/trigger/model/reports_to/ROLE.md",
      all(k in AGENTS_JS for k in (
          'data-aedit-f="model"', 'data-aedit-f="reports_to"',
          'data-aedit-f="name"', 'data-aedit-f="role"',
          'data-aedit-f="trigger"', "data-p='role'")),
      "03-agents.js editor fields")
check("team editor edits name/symbol/color/description",
      all(k in AGENTS_JS for k in (
          'fld("name"', 'data-f="symbol"', 'data-f="color"',
          'data-f="description"')), "openTeamEdit fields")

# 2+3. voice menu: it/en only in the rail-foot popover, locale default, composer free.
# 2026-12-10 INTENT CHANGE (operator: it/en belongs in the sidebar above the
# three dots as an icon): the composer select is GONE; the rail FOOT carries a
# globe (#langBtn) with it/en in its popover. Updated for the INTENDED move.
_m = re.search(r'<div id="langMenu".*?</div>', INDEX, re.S)
_stt = _m.group(0) if _m else ""
check("voice menu has no auto option", "auto" not in _stt, _stt[:200])
check("voice menu offers it+en",
      'data-lang="it"' in _stt and 'data-lang="en"' in _stt)
check("voice icon sits above the three dots in the rail foot",
      'id="langBtn"' in INDEX
      and INDEX.find('id="langBtn"') < INDEX.find('id="moreBtn"'))
check("composer select is gone (row space freed)",
      '<select id="sttLang"' not in INDEX)
_fi = VOICE.find("function _sttLang()")
_fn = VOICE[_fi:(_fi + 900)] if _fi >= 0 else ""
check("voice default is the browser locale, never auto",
      'startsWith("it")' in _fn and '"auto"' not in _fn, _fn[:160])
check("whisper header is always an explicit language",
      "function _sttLangHeader() { return _sttLang(); }" in VOICE)
_m2 = re.search(r"#langMenu\s*\{([^}]*)\}", APP_CSS)
_css = _m2.group(1) if _m2 else ""
check("lang popover opens left of its rail icon",
      "right" in _css and "calc(100%" in _css, _css[:160])
check("lang popover shares the menu card surface",
      "langMenu" in APP_CSS and ".mi[aria-checked" in APP_CSS)

# 4. dispatch notice: word-boundary clips with marker, selection intent kept.
# J161.1: per-run bodies no longer clip at a fixed 600 — they share the
# 1800 notice budget, so a result that fits is carried in full; overflow
# still clips at a word boundary with the ellipsis marker.
check("notice clips per-run bodies at a word boundary (budget-shared)",
      "_clip(body" in JOBS and "_share" in JOBS)
check("notice marks truncation with an ellipsis",
      '+ "…"' in JOBS or "+ \"…\"" in JOBS)
check("no mid-word hard slice remains in the notice",
      "body[:600]" not in JOBS and "aim_of(job)[:200]" not in JOBS)
check("longest-prose selection intent kept (JAG-303)",
      "longest=True" in JOBS and "JAG-303" in JOBS)
NT = sys.modules.get("longrun.orchestrate.jobs")
try:
    sys.path.insert(0, os.path.join(REPO, "src"))
    from longrun.orchestrate import jobs as _J  # noqa: E402
    _long = "ok " + "word " * 20 + "raw-JSON bubble " + "word " * 120
    _job = {"id": "JX", "status": "done",
            "aim": "aim " + "y" * 300,
            "runs": {"A1": {"state": "done", "result": _long}}}
    _txt = _J.JOBS._notice_text(_job)
    _line = [ln for ln in _txt.splitlines() if ln.startswith("A1 (done)")][0]
    # J161.1: this single result (~620 chars) FITS the 1800 budget, so it
    # is carried in full — no clip, no marker; overflow still clips + marks.
    check("notice carries a fitting result in full (no clip, no marker)",
          _long in _line and not _line.endswith("…"), _line[-80:])
    _big_job = {"id": "JY", "status": "done", "aim": "aim",
                "runs": {"A1": {"state": "done", "result": "word " * 900}}}
    _big_line = [ln for ln in _J.JOBS._notice_text(_big_job).splitlines()
                 if ln.startswith("A1 (done)")][0]
    check("notice line ends on a word + marker on overflow, never mid-word",
          _big_line.endswith("…"), _big_line[-80:])
except Exception as e:  # noqa: BLE001 — import surface must not fail the pin
    check("notice clip behaves (live import)", False, str(e)[:200])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
