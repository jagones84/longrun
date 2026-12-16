#!/usr/bin/env python3
"""1983c37caf5b — models page one list one live routing file routing.local.yaml thinking effort own section

WHY: Settings > Models showed TWO model lists (the generated per-stage
pickers and a generic routing table headed as a second list), and the
routing config itself was a shipped file + an invisible DATA-dir overlay
delta — the operator could not tell which file he was editing, and a
"default" he never set appeared to exist. Measured 2026-12-16: the page
carried 10 role pickers + a 31-field routing table + a separate
"Other model stages" group for the same values.

Contract locked here:
  * ONE live routing file: config/routing.local.yaml (gitignored). While
    it does not exist, routing falls back to the shipped EXAMPLE
    config/routing.yaml; the first save writes the WHOLE effective config
    to the local file and never touches the example;
  * a role cleared in the local file stays cleared (no resurrection of
    the example's value on reload);
  * POST /api/routing's writer (routing.update) also carries the global
    keys the one list edits: default_fallbacks, quota_cooldown,
    allowed_models;
  * status() names the live file (live_path / config_path);
  * the Models page structure: Thinking effort is its own section ABOVE
    the list; the list subtitle names routing.local.yaml; no
    routing.overlay.yaml is referenced; the generic routing table is
    routed to the Config panel (settings section panel == "config") and
    no "Default models" second list remains in the settings JS;
  * loadRouting moves the non-role stages (verifier / deep-search /
    embedding / re-ranker) INTO the one grid and removes their old
    group header.

Deterministic: temp routing files via env, no network, no server.

Run: python3 tests/acceptance/1983c37caf5b_models_page_one_list_one_live_routing_file_routing_local_yaml_thinking_effort_own_section.py
"""
import hashlib
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-models-one-list-")
LOCAL = os.path.join(TMP, "routing.local.yaml")
os.environ["LONGRUN_ROUTING_LOCAL"] = LOCAL
os.environ["LONGRUN_ROUTING_CFG"] = os.path.join(REPO, "config", "routing.yaml")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.model import routing  # noqa: E402

EXAMPLE = os.path.join(REPO, "config", "routing.yaml")
ex_before = hashlib.sha256(open(EXAMPLE, "rb").read()).hexdigest()

check("1 bootstrap: no local file yet, roles resolve from the example",
      not os.path.exists(LOCAL)
      and routing.role_model("chat") == "deepseek:deepseek-flash"
      and routing.role_model("reviewer") == "openrouter:meta/muse-ember")

routing.update({"roles": {"chat": {"model": "openrouter:z-ai/glm-5.3-flash"}}})
check("2 first save writes the ONE live file, whole document",
      os.path.isfile(LOCAL) and "glm-5.3-flash" in open(LOCAL, encoding="utf-8").read())
check("3 the shipped example is never rewritten",
      hashlib.sha256(open(EXAMPLE, "rb").read()).hexdigest() == ex_before)
check("4 saved value is the effective value after reload",
      routing.load_config(reload=True) is not None
      and routing.role_model("chat") == "openrouter:z-ai/glm-5.3-flash")

routing.update({"roles": {"chat": {"model": ""}}})
routing.load_config(reload=True)
check("5 a cleared role stays cleared (no example resurrection)",
      routing.role_model("chat") is None, routing.role_model("chat"))

routing.update({"default_fallbacks": ["deepseek:deepseek-flash"],
                "quota_cooldown": False,
                "allowed_models": ["openrouter:meta/muse-ember"]})
cfg = routing.load_config(reload=True)
check("6 global keys ride the same writer into the same file",
      cfg.get("default_fallbacks") == ["deepseek:deepseek-flash"]
      and cfg.get("quota_cooldown") is False
      and cfg.get("allowed_models") == ["openrouter:meta/muse-ember"]
      and routing.quota_cooldown_on() is False)
routing.update({"default_fallbacks": [], "quota_cooldown": True, "allowed_models": []})

st = routing.status()
check("7 status() names the live file",
      st.get("live_path") == LOCAL and st.get("config_path") == LOCAL,
      {k: st.get(k) for k in ("live_path", "config_path")})

check("8 the live file is gitignored like the other local configs",
      "config/routing.local.yaml" in _read(".gitignore"))

index = _read("webui/index.html")
models_cat = index.split('data-cat="models"', 1)[1].split("data-cat=", 1)[0]
check("9 Thinking effort is its own section, above the one list",
      models_cat.index("thinking effort") < models_cat.index("models · one list")
      and 'id="reOn"' in models_cat)
check("10 the list subtitle names the one live file; no overlay is referenced",
      "config/routing.local.yaml" in models_cat
      and "routing.overlay.yaml" not in index)
js17 = _read("webui/assets/app/17-settings-window.js")
check("11 non-role stages are moved INTO the grid, old group header removed",
      "otherModelStages" in js17 and "grid.appendChild" in js17
      and "otherStagesSec" in js17 and "saveRoleFallbacks" in js17)
js12 = _read("webui/assets/app/12-settings.js")
check("12 no second list: no Default-models heading in the settings JS",
      '"Default models"' not in js12 and "Default models" not in js12)

from longrun.core import settings  # noqa: E402
panels = {s["id"]: s.get("panel") for s in settings.sections()}
check("13 the generic routing table is the Config backup, not a Models list",
      panels.get("routing") == "config", panels.get("routing"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
