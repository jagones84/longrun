#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Subagents panel round-trips max_per_run/max_steps, and its) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""44e30dd8b319 — the Subagents panel round-trips max_per_run/max_steps, and its
static defaults never drift from the shipped config

Operator (2026-12-14, img6): *"subagent max turns 64 is too small, increase to 1000!
also where is this parameter settable in a WebUI box of subagents in settings?"* — GET
`/api/subagents` echoed `max_per_run`/`max_steps` but NO input bound them and the POST
never accepted them: the values were runtime-only.

This pins the whole round trip AND the drift guard the operator's own numbers exposed:
the `value=` attributes shipped in `index.html` had gone stale (max_per_run 24, depth 2,
parallel 4) while the config said otherwise.

NOTE 2026-12-14: this test was minted as an EMPTY STUB (0 checks, always green) by the
first worker pass and rewired by hand — a pin that cannot fail is worthless.

Deterministic and offline: reads the shipped HTML/JS/SRC/config, no service, no model.
Run: python3 tests/acceptance/44e30dd8b319_subagents_settings_box_round_trips_max_steps_to_the_overlay.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:200]) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


HTML = _read("webui", "index.html")
JS = _read("webui", "assets", "app", "17-settings-window.js")
SRC = _read("src", "longrun", "core", "api_v02.py")
CFG = _read("config", "subagents.yaml")
TOOLS = _read("config", "tools.yaml")

# ---- A. the two controls exist, as NUMBER inputs ----------------------------
for _el in ("subPerRun", "subMaxSteps"):
    m = re.search(r'id="%s"[^>]*' % _el, HTML)
    check("A %s is a number input" % _el,
          bool(m) and 'type="number"' in m.group(0), m.group(0) if m else "missing")

# ---- B. the GET side is echoed and the loader binds it ---------------------
check("B1 GET /api/subagents exposes max_per_run and max_steps",
      '"max_per_run"' in SRC and '"max_steps"' in SRC)
check("B2 loadSubagents binds both inputs from the payload",
      '$("subPerRun").value = d.max_per_run' in JS
      and '$("subMaxSteps").value = d.max_steps' in JS)

# ---- C. the POST side accepts them and persists through the overlay --------
check("C1 POST /api/subagents accepts max_per_run",
      'if "max_per_run" in body:' in SRC and 'cfg["max_per_run"]' in SRC)
check("C2 POST /api/subagents accepts max_steps",
      'if "max_steps" in body:' in SRC and 'cfg["max_steps"]' in SRC)
check("C3 the write still goes through the ONE overlay writer",
      "_sub.save_cfg(cfg)" in SRC)
check("C4 the save is announced so other windows refresh",
      '"settings.changed"' in SRC and 'os.path.basename(_sub.overlay_path())' in SRC)
check("C5 saveSubagents posts both, only when the input exists",
      "body.max_per_run = Number(" in JS and "body.max_steps = Number(" in JS)

# ---- D. the DRIFT GUARD: a static default equals the shipped config --------
def _yaml_int(text, key, indent=""):
    # A trailing `# comment` is allowed (config/tools.yaml ships one on this row).
    m = re.search(r"^%s%s:\s*'?(\d+)'?\s*(?:#.*)?$" % (indent, re.escape(key)),
                  text, re.MULTILINE)
    return int(m.group(1)) if m else None


def _html_value(el):
    m = re.search(r'id="%s"[^>]*value="(\d+)"' % el, HTML)
    return int(m.group(1)) if m else None


check("D1 Max per run default == config/subagents.yaml max_per_run",
      _html_value("subPerRun") == _yaml_int(CFG, "max_per_run"),
      "%s vs %s" % (_html_value("subPerRun"), _yaml_int(CFG, "max_per_run")))
check("D2 Max steps / child default == config/subagents.yaml max_steps",
      _html_value("subMaxSteps") == _yaml_int(CFG, "max_steps"),
      "%s vs %s" % (_html_value("subMaxSteps"), _yaml_int(CFG, "max_steps")))
check("D3 Max parallel agents default == config/subagents.yaml max_parallel",
      _html_value("subParallel") == _yaml_int(CFG, "max_parallel"),
      "%s vs %s" % (_html_value("subParallel"), _yaml_int(CFG, "max_parallel")))
check("D4 Max depth default == config/tools.yaml runtime.subagent_max_depth",
      _html_value("subDepth") == _yaml_int(TOOLS, "subagent_max_depth", indent=r"\s+"),
      "%s vs %s" % (_html_value("subDepth"),
                    _yaml_int(TOOLS, "subagent_max_depth", indent=r"\s+")))

# ---- E. the labels tell the truth about what each cap does ----------------
check("E1 Max per run is described as LIVE children per parent run, not a total",
      "LIVE subagents ONE parent run" in HTML and "frees as each child ends" in HTML)
check("E2 Max parallel agents stays the harness-wide simultaneity",
      "running at once across the harness" in HTML)

_BAD = RESULTS.count(False)
print("\n%d/%d checks passed%s" % (len(RESULTS) - _BAD, len(RESULTS),
                                  "" if not _BAD else " — FAILED"))
sys.exit(1 if _BAD else 0)
