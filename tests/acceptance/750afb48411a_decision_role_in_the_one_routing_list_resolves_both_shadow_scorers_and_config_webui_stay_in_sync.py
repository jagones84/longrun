#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (decision role in the one routing list resolves both shadow scorers and config/webui stay in sync) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""750afb48411a — decision role in the one routing list resolves both shadow scorers and config/webui stay in sync

WHY: the two Jev-pilot shadow scorers (tier choice, after-stage support)
were wired sideways — tier_shadow had its own config section, the
after-stage scorer named its model in a module constant, and neither
appeared in Settings ▸ Models. The operator rule (2026-12-16, restated
2026-12-21): ONE model list, ONE live file (config/routing.local.yaml),
config⇄WebUI realtime synced — the UI may never hold a value the file
does not. Now `roles.decision.model` is a row of that same list and
`model/decision_source.py` is its only reader; both shadows resolve
their scorer through it.

Contract:
  P) parse_ref: the ref grammar (jevlike / chat / embedding / unset).
  R) resolve(): role -> source; unset role or decision.enabled=false
     -> None (the choice shadow is absent, never a guessed scorer).
  C) choice_predict(): unset -> None; a chat source serves a judge
     choice (one-hot); a jevlike source yields a callable predictor.
  S) support_scorer(): only a chat source serves support (judge);
     jevlike/unset -> None (the embedding scorer stays, see
     harness/after_stage_shadow.py).
  T) tier_shadow live path (no explicit cfg): no decision role in the
     live file -> observe() is None; role set but checkpoint missing
     -> None (fail-open).
  Y) config⇄UI sync through the ONE writer/reader the WebUI uses
     (routing.update / routing.status, i.e. POST/GET /api/routing):
     update() lands in the live file on disk; a direct file edit is
     what status() reports next. All writes go to a tempdir file via
     LONGRUN_ROUTING_LOCAL — never the operator's real file.
  W) surfaces: the Models grid carries the decision role alias + the
     decision parameter rows, and the settings backup form carries the
     decision fields — generated from the same config, no second list.

Run: python3 tests/acceptance/750afb48411a_decision_role_in_the_one_routing_list_resolves_both_shadow_scorers_and_config_webui_stay_in_sync.py
"""
import copy
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

_TMP = tempfile.mkdtemp(prefix="decision-role-pin-")
_LIVE = os.path.join(_TMP, "routing.local.yaml")
os.environ["LONGRUN_ROUTING_LOCAL"] = _LIVE
os.environ.pop("LONGRUN_TIER_SHADOW", None)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _write_live(doc):
    import yaml
    with open(_LIVE, "w", encoding="utf-8") as fh:
        yaml.safe_dump(doc, fh)


def _read_live():
    import yaml
    with open(_LIVE, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


_BASE = {"roles": {"chat": {"model": "deepseek:deepseek-flash"},
                   "decision": {"model": "jevlike:/tmp/ck.pt"}},
         "decision": {"enabled": True, "jevlike_path": "/jl"},
         "default_fallbacks": [], "allowed_models": []}

try:
    from longrun.model import decision_source as DS
    from longrun.model import routing
except Exception as exc:
    check("imports", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

# ---------------------------------------------------------------- P) parse
check("P1 empty ref is no source", DS.parse_ref("")["kind"] is None
      and DS.parse_ref(None)["kind"] is None and DS.parse_ref("@chat")["kind"] is None)
check("P2 jevlike ref + checkpoint", DS.parse_ref("jevlike:/x/y.pt")["kind"] == "jevlike"
      and DS.parse_ref("jevlike:/x/y.pt")["checkpoint"] == "/x/y.pt"
      and DS.parse_ref("jevlike:")["checkpoint"] == "")
check("P3 provider ref is a chat judge", DS.parse_ref("openrouter:meta/muse-ember-1.1")["kind"] == "chat")
check("P4 embedding ref", DS.parse_ref("local:all-MiniLM-L6-v2")["kind"] == "embedding"
      and DS.parse_ref("openai:text-embedding-3-small")["kind"] == "embedding")

# ------------------------------------------------------------- R) resolve
check("R1 jevlike role resolves with section params",
      (lambda s: s and s["kind"] == "jevlike" and s["checkpoint"] == "/tmp/ck.pt"
       and s["jevlike_path"] == "/jl")(DS.resolve(config=copy.deepcopy(_BASE))))
_no_role = {"roles": {"chat": {"model": "deepseek:deepseek-flash"}}, "decision": {"enabled": True}}
check("R2 unset role -> None", DS.resolve(config=copy.deepcopy(_no_role)) is None)
_off = copy.deepcopy(_BASE)
_off["decision"]["enabled"] = False
check("R3 decision.enabled=false -> None", DS.resolve(config=_off) is None)
_chat = {"roles": {"decision": {"model": "openrouter:meta/muse-ember-1.1"}},
         "decision": {"enabled": True}}
check("R4 chat role resolves", (DS.resolve(config=copy.deepcopy(_chat)) or {})["kind"] == "chat")

# ------------------------------------------------------- C) choice factory
check("C1 unset role -> no choice predictor",
      DS.choice_predict(["cheap", "strong"], config=copy.deepcopy(_no_role)) is None)
_fn = DS.choice_predict(["cheap", "standard", "strong"], config=copy.deepcopy(_BASE))
check("C2 jevlike source yields a callable predictor", callable(_fn))
try:
    from longrun.plan import judge as _judge
    _orig_ask = _judge.ask_json
    _judge.ask_json = lambda prompt, model=None, timeout=None: {"choice": 1}
    try:
        _fn2 = DS.choice_predict(["cheap", "standard", "strong"],
                                 config=copy.deepcopy(_chat))
        check("C3 chat source serves a judge choice (one-hot)",
              _fn2 is not None and _fn2("some task") == [0.0, 1.0, 0.0])
        # ------------------------------------------- S) support factory
        _judge.ask_json = lambda prompt, model=None, timeout=None: {"supported": True}
        _sup = DS.support_scorer(config=copy.deepcopy(_chat))
        _v = _sup(["the sky is blue"], ["the sky is blue today"]) if _sup else None
        check("S1 chat source serves per-claim support",
              bool(_v) and _v[0]["supported"] is True and _v[0]["score"] == 1.0, _v)
    finally:
        _judge.ask_json = _orig_ask
except Exception as exc:
    check("C3/S1 judge-backed factories", False, exc)
check("S2 jevlike source does not serve support",
      DS.support_scorer(config=copy.deepcopy(_BASE)) is None)
check("S3 unset role does not serve support",
      DS.support_scorer(config=copy.deepcopy(_no_role)) is None)

# ------------------------------------------- T) tier shadow live path
_write_live({"roles": {"chat": {"model": "deepseek:deepseek-flash"}},
             "default_fallbacks": [], "allowed_models": []})
try:
    from longrun.model import tier_shadow as TS
    _emitted = []
    check("T1 no decision role -> tier shadow absent",
          TS.observe("write a haiku about rain", "deepseek:deepseek-flash",
                     emit_fn=lambda k, d: _emitted.append(k)) is None
          and not _emitted)
    _write_live(copy.deepcopy(_BASE))
    check("T2 jevlike role, missing checkpoint -> absent (fail-open)",
          TS.observe("write a haiku about rain", "deepseek:deepseek-flash",
                     emit_fn=lambda k, d: _emitted.append(k)) is None)
except Exception as exc:
    check("T tier shadow live path", False, exc)

# ------------------------------------------------- Y) config <-> UI sync
try:
    _write_live(copy.deepcopy(_BASE))
    _st = routing.status()
    check("Y1 status (the WebUI read) shows the file's decision role",
          (((_st.get("config") or {}).get("roles") or {}).get("decision") or {}).get("model")
          == "jevlike:/tmp/ck.pt", (_st.get("roles") or {}).get("decision"))
    routing.update({"roles": {"decision": {"model": "openrouter:meta/muse-ember-1.1"}}})
    check("Y2 update (the WebUI write) lands in the live file",
          (_read_live().get("roles") or {}).get("decision", {}).get("model")
          == "openrouter:meta/muse-ember-1.1", _read_live().get("roles"))
    routing.update({"decision": {"enabled": False, "jevlike_path": "/jl2"}})
    _doc = _read_live()
    check("Y3 decision section write lands in the live file",
          (_doc.get("decision") or {}).get("enabled") is False
          and (_doc.get("decision") or {}).get("jevlike_path") == "/jl2", _doc.get("decision"))
    check("Y4 disabled section -> resolve() None on the live file",
          DS.resolve() is None)
    _doc["decision"]["enabled"] = True
    _doc["roles"]["decision"]["model"] = "jevlike:"
    _write_live(_doc)
    _st2 = routing.status()
    check("Y5 a direct file edit is what status() reports next (no cache truth)",
          (((_st2.get("config") or {}).get("roles") or {}).get("decision") or {}).get("model")
          == "jevlike:" and (DS.resolve() or {}).get("kind") == "jevlike")
    _dc = routing.DEFAULT_CONFIG
    check("Y6 defaults carry the decision role + section (fresh-clone shape)",
          "decision" in (_dc.get("roles") or {})
          and (_dc.get("decision") or {}).get("enabled") is True
          and "jevlike_path" in (_dc.get("decision") or {}))
    import yaml as _yaml
    with open(os.path.join(REPO, "config", "routing.yaml"), encoding="utf-8") as fh:
        _ship = _yaml.safe_load(fh) or {}
    check("Y7 shipped example carries the decision row, unset",
          ((_ship.get("roles") or {}).get("decision") or {}).get("model") == ""
          and (_ship.get("decision") or {}).get("enabled") is True)
except Exception as exc:
    check("Y config/webui sync", False, exc)

# ------------------------------------------------------------- W) surfaces
try:
    with open(os.path.join(SRC, "longrun", "core", "settings.py"), encoding="utf-8") as fh:
        _set_src = fh.read()
    check("W1 settings backup form carries the decision fields",
          "decision.enabled" in _set_src and "decision.jevlike_path" in _set_src)
    with open(os.path.join(REPO, "webui", "assets", "app",
                           "17-settings-window.js"), encoding="utf-8") as fh:
        _js = fh.read()
    check("W2 Models grid carries the decision role + parameter rows",
          "decision · Jev-like shadows" in _js
          and "decision model · enabled" in _js
          and "decision model · jevlike path" in _js
          and "{ decision: { enabled: dcIn.checked" in _js)
    with open(os.path.join(SRC, "longrun", "model", "tier_shadow.py"), encoding="utf-8") as fh:
        _ts_src = fh.read()
    check("W3 tier_shadow resolves through the decision source",
          "decision_source" in _ts_src and "resolve()" in _ts_src)
    with open(os.path.join(SRC, "longrun", "harness", "after_stage_shadow.py"),
              encoding="utf-8") as fh:
        _as_src = fh.read()
    check("W4 after-stage shadow resolves through the decision source",
          "decision_source" in _as_src and "support_scorer" in _as_src)
except Exception as exc:
    check("W surfaces", False, exc)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
