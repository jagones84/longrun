#!/usr/bin/env python3
"""45fbb10fd1ec — the three "done" verdicts are declared and merged by one read-only done contract

WHY: Longrun has THREE independent ways to decide a run/turn is done —
deterministic acceptance predicates (`agent.acceptance`), the independent
turn verifier (`plan.turn_verify`), and the loop's continue/stop judge
(`plan.keepgoing`). They are consumed in different places and NEVER summarised
together, so nobody can answer "what does 'done' mean for THIS turn?" in ONE
place (G5 seam: verify <-> loop).

`plan.done_contract` is that ONE place. It is READ-ONLY and ADDITIVE: it
declares which layers apply (`status`) and merges verdicts a caller already
holds (`assemble`). It never decides when a run closes or retries — nothing in
the run loop imports it, so the default path is unchanged.

Deterministic, no model, no network (the contract is pure config + given data).

Run: python3 tests/acceptance/45fbb10fd1ec_the_three_done_verdicts_are_declared_and_merged_by_one_read_only_done_contract.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-45fb-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with open(os.path.join(REPO, rel), "r", encoding="utf-8") as fh:
        return fh.read()


# ---- A: the contract module exists and declares the three layers -------------
try:
    from longrun.plan import done_contract            # noqa: E402
    _import_err = None
except Exception as exc:  # noqa: BLE001
    done_contract = None
    _import_err = exc

check("A1 longrun.plan.done_contract imports", done_contract is not None, _import_err)

if done_contract is not None:
    check("A2 the three layers are declared in priority order",
          getattr(done_contract, "LAYERS", None)
          == ("acceptance", "turn_verify", "keepgoing"),
          getattr(done_contract, "LAYERS", None))
    check("A3 assemble / status / done are callable",
          all(callable(getattr(done_contract, n, None))
              for n in ("assemble", "status", "done")))
    check("A4 the layer sources name the real modules",
          getattr(done_contract, "SOURCES", None) == {
              "acceptance": "longrun.agent.acceptance",
              "turn_verify": "longrun.plan.turn_verify",
              "keepgoing": "longrun.plan.keepgoing",
          },
          getattr(done_contract, "SOURCES", None))

    # ---- B: status() resolves each layer's enablement from config -----------
    _st = done_contract.status(override={"turn_verify": {"enabled": False},
                                         "runtime": {"autocontinue": True}})
    _layers = {row["name"]: row for row in _st.get("layers", [])}
    check("B1 status lists exactly the three layers",
          list(_layers.keys()) == ["acceptance", "turn_verify", "keepgoing"],
          list(_layers.keys()))
    check("B2 acceptance is always available (caller-supplied predicates)",
          _layers.get("acceptance", {}).get("enabled") is True, _layers.get("acceptance"))
    check("B3 turn_verify enablement comes from the turn_verify config",
          _layers.get("turn_verify", {}).get("enabled") is False, _layers.get("turn_verify"))
    check("B4 keepgoing enablement comes from runtime.autocontinue",
          _layers.get("keepgoing", {}).get("enabled") is True, _layers.get("keepgoing"))
    check("B5 status marks each layer's source module",
          _layers.get("turn_verify", {}).get("module") == "longrun.plan.turn_verify",
          _layers.get("turn_verify"))
    check("B6 a live status (no override) still returns three layers",
          len(done_contract.status().get("layers", [])) == 3)

    # ---- C: assemble() normalises the three verdict shapes ------------------
    # a passing acceptance verdict = check_predicates output (predicate->holds)
    _pass = {"tests pass": {"holds": True, "evidence": "ok"}}
    _fail = {"tests pass": {"holds": False, "evidence": "0/1"}}
    _tv_ok = {"ok": True, "missing": []}
    _tv_bad = {"ok": False, "missing": ["step 3 not done"]}
    _kg_stop = {"continue": False, "reason": "goal_reached"}
    _kg_go = {"continue": True, "reason": "no_progress"}

    _c = done_contract.assemble()
    check("C1 an empty assemble has no layer present and done is unknown",
          _c["layers"]["acceptance"]["present"] is False
          and _c["layers"]["turn_verify"]["present"] is False
          and _c["layers"]["keepgoing"]["present"] is False
          and _c["done"] is None, _c)

    _c = done_contract.assemble(acceptance=_pass, turn_verify=_tv_ok, keepgoing=_kg_stop)
    check("C2 all three present and satisfied -> done True", _c["done"] is True, _c)
    check("C3 acceptance is normalised to ok True with the predicate count",
          _c["layers"]["acceptance"]["ok"] is True
          and _c["layers"]["acceptance"]["n"] == 1, _c["layers"]["acceptance"])
    check("C4 turn_verify is normalised to complete True",
          _c["layers"]["turn_verify"]["complete"] is True, _c["layers"]["turn_verify"])
    check("C5 keepgoing is normalised to continue False",
          _c["layers"]["keepgoing"]["continue"] is False, _c["layers"]["keepgoing"])

    _c = done_contract.assemble(acceptance=_fail)
    check("C6 a failing predicate -> not done", _c["done"] is False, _c)
    _c = done_contract.assemble(turn_verify=_tv_bad)
    check("C7 an incomplete turn_verify -> not done (and missing kept)",
          _c["done"] is False
          and _c["layers"]["turn_verify"]["missing"] == ["step 3 not done"], _c)
    _c = done_contract.assemble(keepgoing=_kg_go)
    check("C8 the loop still working -> not done", _c["done"] is False, _c)

    check("C9 done() mirrors the assembled verdict",
          done_contract.done(done_contract.assemble(acceptance=_pass,
                                                    turn_verify=_tv_ok,
                                                    keepgoing=_kg_stop)) is True)

    _c = done_contract.assemble(acceptance={})
    check("C10 an EMPTY acceptance verdict is not present (no vacuous done)",
          _c["layers"]["acceptance"]["present"] is False and _c["done"] is None, _c)
    _c = done_contract.assemble(acceptance={"p": "not-a-dict"})
    check("C11 a non-dict predicate value cannot crash assemble",
          _c["layers"]["acceptance"]["ok"] is False and _c["done"] is False, _c)

    # ---- D: additive — the run loop does NOT import the contract ------------
    _agent = _read("src/longrun/agent/agent.py")
    check("D1 the run loop does not import done_contract (read-only surface)",
          "done_contract" not in _agent)

    # ---- E: the additive read route is wired --------------------------------
    _api = _read("src/longrun/core/api_v02.py")
    check("E1 api_v02 serves GET /api/done-contract",
          '"/api/done-contract"' in _api)
    check("E2 the route reads through done_contract.status(",
          "done_contract.status(" in _api)

    # ---- F: config locks — the two configurable layers ship declared --------
    _cfg = _read("config/tools.yaml")
    check("F1 tools.yaml declares the turn_verify section",
          "turn_verify:" in _cfg)
    check("F2 tools.yaml declares the runtime section (keepgoing)",
          "runtime:" in _cfg)


print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
