#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the My Artifacts list cap is ONE config value, settable from the WebUI.) — pins wording/structure/call-shape in core, src/longrun/core, src/longrun/tools; drift reddens it with the behaviour intact
"""43a3a4e1e1cd — the My Artifacts list cap is ONE config value, settable from the WebUI.

Source (operator, 2026-12-07): *"My Artifacts 500 of 3312 files — perche la pagina
mostra solo 500? c e un config o un limite hardcoded? lo incrementi? e settabile
dalla webui? … niente hardcoding … incrementa quel limite se davvero c'è."*

The defect was TWO hardcoded numbers on one path: a `limit: "500"` in the WebUI and
a `min(2000, …)` clamp in `tools/edits.py` — so a 3312-file workspace could never
show more than 500 rows.

Locked here:
  A the value lives in `config/tools.yaml ▸ limits` and `context_limits` (its ONE
    reader), and the shipped value was INCREMENTED past the old 500 / 2000;
  B the WebUI and the HTTP endpoint carry NO literal limit — the server bounds
    every request from the config key;
  C the same key is settable from the WebUI (a Settings ▸ Harness card);
  D functionally: the cap bounds the ROWS, the count still reports the TOTAL, a
    smaller request is honoured, a larger one is clamped, and it applies to every
    scope (single folder, union, journal, and the HTTP handler).

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/43a3a4e1e1cd_artifacts_list_cap.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="v1700-")
WORK = os.path.join(TMP, "workspace")
for _d in ("config", "sessions", "edits", "runs", "graphs", WORK):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_BROWSE_ROOTS"] = WORK
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import edits as E            # noqa: E402
from longrun.core import settings as SET        # noqa: E402
from longrun.core import api_v02 as A           # noqa: E402
from longrun.model import context_limits as CL  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


# ---- A) one config value, incremented --------------------------------------
import yaml  # noqa: E402
_cfg = yaml.safe_load(_read("config", "tools.yaml")) or {}
_val = (_cfg.get("limits") or {}).get("artifacts_list_limit")
check("A1 the cap lives in config/tools.yaml ▸ limits", isinstance(_val, int), _val)
check("A2 the shipped value was INCREMENTED past the old 500 (and the old 2000 clamp)",
      isinstance(_val, int) and _val >= 2000, _val)
check("A3 context_limits declares it as the SAME number (one source of truth)",
      CL.LIMITS_DEFAULTS.get("artifacts_list_limit") == _val,
      CL.LIMITS_DEFAULTS.get("artifacts_list_limit"))
check("A4 it carries an env override (tests / one-off runs)",
      CL.LIMITS_ENV.get("artifacts_list_limit") == "LONGRUN_ARTIFACTS_LIST_LIMIT")
check("A5 the shipped default already covers the operator's 3312-file workspace",
      isinstance(_val, int) and _val >= 3312, _val)

# ---- B) no literal limit on the path ---------------------------------------
_edits = _read("src", "longrun", "tools", "edits.py")
check("B1 edits.py has the ONE cap resolver over the config key",
      "def _artifact_limit(" in _edits and "artifacts_list_limit" in _edits
      and "context_limits" in _edits)
check("B2 the hardcoded clamps are gone (500 default, 2000 ceiling)",
      "min(2000" not in _edits and "limit=500" not in _edits)
_api = _read("src", "longrun", "core", "api_v02.py")
check("B3 the endpoint no longer hardcodes 500 for a missing limit",
      'q.get("limit", 500)' not in _api)
_ui = _read("webui", "assets", "app", "19-knowledge-docs.js")
check("B4 the page carries no literal limit of its own",
      'limit: "500"' not in _ui and "artifacts_list_limit" in _ui)
check("B5 the page NAMES the cap it was given and where to raise it",
      "_art.limit" in _ui and "Settings ▸ Harness" in _ui and '" · cap "' in _ui)

# ---- C) settable from the WebUI on the SAME key -----------------------------
_paths = {f["path"] for s in SET.sections() if s["file"] == "tools.yaml"
          for f in s["fields"]}
check("C1 the cap is a Settings field, on the same config key",
      "limits.artifacts_list_limit" in _paths, sorted(p for p in _paths if "artifacts" in p))
_card = next((s for s in SET.sections() if s.get("id") == "artifacts_list"), {})
check("C2 the card lives in Settings ▸ Harness and the field is an int",
      _card.get("panel") == "harness"
      and any(f["path"] == "limits.artifacts_list_limit" and f.get("type") == "int"
              for f in _card.get("fields", [])),
      (_card.get("panel"), _card.get("fields")))
# update() writes through the owning module; keep the write OFF disk (like f523e771060d).
_orig_save = SET._save
_cap = {}


def _fake_save(name, clean):
    _cap["name"] = name
    _cap["clean"] = clean
    return {}


try:
    SET._save = _fake_save
    ok = SET.update({"file": "tools.yaml",
                     "values": {"limits.artifacts_list_limit": 1234}})
finally:
    SET._save = _orig_save
check("C3 a WebUI save writes the SAME config key as an int",
      ok.get("ok") and _cap.get("name") == "tools.yaml"
      and _cap.get("clean") == {"limits.artifacts_list_limit": 1234}, (ok, _cap))

# ---- D) the cap bounds the rows, never the total ----------------------------
WS = os.path.join(WORK, "proj")
os.makedirs(WS, exist_ok=True)
for _n, _ext in (("a", ".md"), ("b", ".html"), ("c", ".png"), ("d", ".csv"), ("e", ".py")):
    with open(os.path.join(WS, _n + _ext), "w", encoding="utf-8") as f:
        f.write("x\n")

os.environ["LONGRUN_ARTIFACTS_LIST_LIMIT"] = "2"
try:
    w = E.workspace_artifacts(WS)
    check("D1 the cap bounds the ROWS but the count reports the TOTAL",
          len(w.get("artifacts") or []) == 2 and w.get("count") == 5 and w.get("limit") == 2,
          (len(w.get("artifacts") or []), w.get("count"), w.get("limit")))
    check("D2 a request for FEWER rows is honoured",
          len(E.workspace_artifacts(WS, limit=1).get("artifacts") or []) == 1)
    _big = E.workspace_artifacts(WS, limit=999)
    check("D3 a request ABOVE the cap cannot exceed it",
          len(_big.get("artifacts") or []) == 2 and _big.get("limit") == 2, _big.get("limit"))
    u = E.workspaces_artifacts([WS])
    check("D4 the union scope uses the same cap",
          len(u.get("artifacts") or []) == 2 and u.get("count") == 5 and u.get("limit") == 2,
          (len(u.get("artifacts") or []), u.get("count"), u.get("limit")))
    check("D5 the journal scope carries the cap too", E.artifacts().get("limit") == 2)
    h = A.artifacts_list({"scope": "workspace", "workspace": WS, "root": WORK})
    check("D6 the HTTP handler returns the effective cap",
          h.get("limit") == 2 and len(h.get("artifacts") or []) == 2 and h.get("count") == 5,
          (h.get("limit"), len(h.get("artifacts") or []), h.get("count")))
finally:
    os.environ.pop("LONGRUN_ARTIFACTS_LIST_LIMIT", None)

# D7: with no env override the SHIPPED default is what bounds a request.
_nobig = E.workspace_artifacts(WS, limit=1_000_000)
check("D7 without an override the request is bounded by the shipped default",
      _nobig.get("limit") == _val and len(_nobig.get("artifacts") or []) == 5,
      (_nobig.get("limit"), len(_nobig.get("artifacts") or [])))

print("\n---")
_ok = sum(RESULTS)
print("%d/%d PASS" % (_ok, len(RESULTS)))
sys.exit(0 if _ok == len(RESULTS) else 1)
