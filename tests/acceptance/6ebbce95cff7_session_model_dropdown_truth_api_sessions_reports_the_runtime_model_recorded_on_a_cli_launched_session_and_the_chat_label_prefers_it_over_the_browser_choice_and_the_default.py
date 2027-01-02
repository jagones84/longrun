#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (session model dropdown truth: /api/sessions reports the runtime model recorded on a CLI-launched) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""6ebbce95cff7 — session model dropdown truth: /api/sessions reports the runtime model recorded on a CLI-launched session and the chat label prefers it over the browser choice and the default

WHY: measured live on 2026-12-21, sessions `muse-ab-nano-t1..t4` were
launched through the API with an explicit
`openrouter:mistralai/mistral-5-nano` model. Their session documents carry
NO top-level `model` (an explicit chat model is per-turn, not a pin), while
the turn-end runtime snapshot `ctx.model` records Nano. `/api/sessions`
served only the top-level field, so the WebUI cache held "" for those
sessions and `modelLabel()` fell through to the browser-saved model — the
operator saw a different model in the dropdown from the one that answered.

Contract pinned here:
  * `/api/sessions` (which serves `stores.list_sessions()`) reports, in the
    row's `model`, the session's recorded answering model: the explicit
    session pin when one is set, else the runtime model recorded in `ctx`;
  * the WebUI session cache is filled from that row, and `modelLabel()`
    prefers it over BOTH the browser-saved `sf_model` and the declared
    default;
  * a default session still labels as the default (name + " *").

Deterministic: throwaway LONGRUN_* dirs, no network, no live model.

Run: python3 tests/acceptance/6ebbce95cff7_session_model_dropdown_truth_api_sessions_reports_the_runtime_model_recorded_on_a_cli_launched_session_and_the_chat_label_prefers_it_over_the_browser_choice_and_the_default.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-model-truth-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import stores  # noqa: E402

RESULTS = []

NANO = "openrouter:mistralai/mistral-5-nano"
EMBER = "openrouter:meta/muse-ember-1.1"
SPARK = "openrouter:meta/muse-spark-1.3"
PIN = "deepseek:deepseek-reasoner"


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _write(doc):
    path = os.path.join(os.environ["LONGRUN_SESSIONS_DIR"], doc["id"] + ".json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)


def _doc(sid, model_marker, ctx_model):
    doc = {
        "id": sid,
        "title": "session " + sid,
        "created": 1.0,
        "messages": [
            {"role": "user", "content": "ping", "ts": 2.0},
            {"role": "assistant", "content": "pong", "ts": 3.0},
        ],
        "ctx": {"tokens_used": 10, "budget_tokens": 100, "pct": 10.0,
                "model": ctx_model, "at": 3.0},
    }
    if model_marker is not None:
        doc["model"] = model_marker
    return doc


# The A/B shape: NO top-level model; the runtime snapshot is the only record.
_write(_doc("cli-nano", None, NANO))
# A pin set after earlier turns is the session record's current model.
_write(_doc("pinned", PIN, NANO))
# A default session: pin and runtime agree on the declared default.
_write(_doc("defaulted", EMBER, EMBER))

rows = {r["id"]: r for r in stores.list_sessions()}

_httpapi_src = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
                    encoding="utf-8").read()
check("A1 /api/sessions source serves stores.list_sessions()",
      # 2026-12-26 (scale mandate): the route now builds the rows once
      # (`_rows = list_sessions()`), annotates naming AFTER the architect
      # ensure, and returns `{"sessions": _rows}` — no single-expression form.
      "list_sessions()" in _httpapi_src
      and "annotate_naming(_rows)" in _httpapi_src
      and '"sessions": _rows' in _httpapi_src)
check("A2 a CLI/API-launched session is reported with its runtime model",
      rows.get("cli-nano", {}).get("model") == NANO,
      rows.get("cli-nano"))
check("A3 an explicit session pin wins over the older runtime snapshot",
      rows.get("pinned", {}).get("model") == PIN,
      rows.get("pinned"))
check("A4 a default session reports the default model",
      rows.get("defaulted", {}).get("model") == EMBER,
      rows.get("defaulted"))


def fn_body(src, sig, maxlen=9000):
    i = src.find(sig)
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, min(len(src), j + maxlen)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    return src[i:i + maxlen]


APP = os.path.join(REPO, "webui", "assets", "app")
M = open(os.path.join(APP, "14-models-approvals.js"), encoding="utf-8").read()
S = open(os.path.join(APP, "09-sessions.js"), encoding="utf-8").read()
SHORT = fn_body(M, "function _modelShort(ref)")
CUR = fn_body(M, "function currentModel()")
LABEL = fn_body(M, "function modelLabel()")

check("B1 the sessions load caches each row's model per session",
      "_sessModel[s.id] = s.model || \"\"" in S)
check("B2 the label logic is extractable for the behaviour harness",
      bool(SHORT and CUR and LABEL))

HARNESS = r"""
const store = { sf_model: "__SPARK__" };
global.localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
let sessionId = "cli-nano";
let _sessModel = { "cli-nano": "__NANO__", "defaulted": "__EMBER__" };
let _defaultModelRef = "__EMBER__";
const btn = { title: "", _n: { textContent: "" },
  querySelector: () => btn._n };
global.$ = () => btn;
__SHORT__
__CUR__
__LABEL__
const out = {};
modelLabel();
out.nano = btn._n.textContent; out.nanoTitle = btn.title;
sessionId = "defaulted";
modelLabel();
out.defaulted = btn._n.textContent; out.defaultedTitle = btn.title;
console.log(JSON.stringify(out));
"""
js = (HARNESS.replace("__SHORT__", SHORT).replace("__CUR__", CUR)
      .replace("__LABEL__", LABEL).replace("__NANO__", NANO)
      .replace("__EMBER__", EMBER).replace("__SPARK__", SPARK))
jspath = os.path.join(TMP, "label-harness.js")
with open(jspath, "w", encoding="utf-8") as fh:
    fh.write(js)
try:
    proc = subprocess.run(["node", jspath], capture_output=True, text=True,
                          timeout=30)
    out = json.loads(proc.stdout.strip().splitlines()[-1]) \
        if proc.stdout.strip() else {}
except Exception as e:  # noqa: BLE001
    out = {}
    check("B3 node harness runs", False, str(e))
check("B3 the label shows the session's runtime model, not the browser choice",
      out.get("nano") == "mistral-5-nano", out)
check("B4 the label tooltip carries the full runtime ref",
      NANO in (out.get("nanoTitle") or ""), out)
check("B5 a default session still labels as the declared default",
      out.get("defaulted") == "muse-ember-1.1 *"
      and EMBER in (out.get("defaultedTitle") or ""), out)

FEED = open(os.path.join(APP, "15-feed.js"), encoding="utf-8").read()
from longrun.agent import agents as _agents_mod  # noqa: E402

_agents_mod.REGISTRY.designate("sess-reconcile", model=EMBER)
_write(_doc("sess-reconcile", None, NANO))
stores.reconcile_agent_models()
_rec = {r["id"]: r for r in stores.list_sessions()}["sess-reconcile"]
check("A5 the boot reconcile never fabricates a pin over the runtime record",
      _rec["model"] == NANO
      and (stores.load_session("sess-reconcile") or {}).get("model") is None
      and (_agents_mod.REGISTRY.get("sess-reconcile") or {}).get("model") == NANO,
      "row=%s agent=%s" % (_rec["model"],
                           (_agents_mod.REGISTRY.get("sess-reconcile") or {}).get("model")))

check("C1 a foreign turn's end re-reads the server list when its model "
      "differs from the cached one",
      "function _syncModelOnDone(d)" in FEED
      and "(_sessModel[d.session] || \"\") === d.model" in FEED
      and FEED.count("_syncModelOnDone(d);") == 2,
      "helper + both chat.done paths (replay and live)")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
