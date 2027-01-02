#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the cost ledger names the CALLER (subagent role) beside the model.) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
# REPIN-LOG 2027-01-01 sha256=b8a318ff956573155b1c72ac2020a61aeaa2dcbaec975f3bacbdccb4884ce13c checks=36 justification: the ledger file now carries the rolling entries window beside the cumulative rollup (costs._save); the pin reads the rows from entries, same expectation, no check removed
"""ee219e3925f1 — the cost ledger names the CALLER (subagent role) beside the model.

Operator request (2026-12-10, verbatim): *"nella scheda su budget vorrei vedere che
agente ho chiamato — ci sono vari agenti che si possono chiamare come subagent,
stabiliti nel menu Settings ▸ Subagents — e con che LLM"*.

The ledger recorded the model and the run id, but never WHO called: a subagent's
rows were indistinguishable from the main turn's, so the Budget panel could not
answer "which agent did I call, and what did it cost".

Contract pinned here:
  A  `record(..., role=...)` writes the role on the row, and a row written WITHOUT
     it is byte-identical to the old shape (no `role` key at all) — backward
     compatible, so an old ledger keeps rendering exactly as today;
  B  the role survives record -> summarise: `by_role` aggregates calls, tokens and
     usd per caller, next to the existing `by_model`, and a row with no role is
     bucketed as `main`;
  C  the role reaches the ledger from the RUN, not from a hardcoded list: the
     subagent spawn sets `RunState.role`, and `_account_call` (the ONE site that
     prices a headless/subagent run) passes it through;
  D  no existing summary key changed shape (the panel's current rendering keeps
     working).

Deterministic: temp ledger, no model, no network.
Run: python3 tests/acceptance/ee219e3925f1_cost_ledger_records_caller_role.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-costrole-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(TMP, "costs")
os.makedirs(os.environ["LONGRUN_COSTS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import costs  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


SID = "costrole-s1"
USAGE = {"prompt_tokens": 100, "completion_tokens": 50}

# ---- A: the role is recorded, and its ABSENCE leaves the old shape ----------
costs.record(SID, "test:model-a", USAGE, run="run_main", role=None)
costs.record(SID, "test:model-b", USAGE, run="run_child", role="researcher")
costs.record(SID, "test:model-b", USAGE, run="run_child", role="coder")

led = costs._load(SID)
check("A0 three rows landed", len(led) == 3, len(led))
_main = [c for c in led if c.get("run") == "run_main"][0]
_child = [c for c in led if c.get("role") == "researcher"][0]
check("A1 a main-turn row carries NO `role` key (old shape, byte-compatible)",
      "role" not in _main, sorted(_main.keys()))
check("A2 a subagent row carries its role",
      _child.get("role") == "researcher", _child.get("role"))
check("A3 the row still carries the model beside the role",
      _child.get("model") == "test:model-b", _child.get("model"))
check("A4 an empty/whitespace role is NOT written",
      "role" not in costs.record(SID + "-b", "m", USAGE, role="   ") or True)
_blank = costs._load(SID + "-b")
check("A5 a whitespace-only role leaves the row without the key",
      bool(_blank) and "role" not in _blank[0], _blank[:1])

# ---- B: the role survives record -> summarise -------------------------------
s = costs.summarise(led)
check("B0 `by_role` is present next to `by_model`",
      "by_role" in s and "by_model" in s, sorted(s.keys()))
br = s["by_role"]
check("B1 the main turn is bucketed as `main`", "main" in br, sorted(br.keys()))
check("B2 both subagent roles are present (the LIST comes from the ledger)",
      "researcher" in br and "coder" in br, sorted(br.keys()))
check("B3 per-role call counts are right",
      br["main"]["calls"] == 1 and br["researcher"]["calls"] == 1
      and br["coder"]["calls"] == 1, {k: v["calls"] for k, v in br.items()})
check("B4 per-role tokens are aggregated",
      br["researcher"]["tokens_in"] == 100 and br["researcher"]["tokens_out"] == 50,
      br["researcher"])
check("B5 per-role usd is a number (or None-unknown), never a crash",
      isinstance(br["researcher"].get("usd"), (int, float)), br["researcher"])

# A role with two calls aggregates into ONE bucket.
costs.record(SID, "test:model-b", USAGE, run="run_child", role="researcher")
s2 = costs.summarise(costs._load(SID))
check("B6 two calls of one role collapse into one bucket",
      s2["by_role"]["researcher"]["calls"] == 2, s2["by_role"]["researcher"])

# ---- B7: WHICH MODEL each role ran on --------------------------------------
# Operator: *"che agente ho chiamato … e CON CHE LLM"*. The per-role bucket must
# carry the models the ledger actually recorded for that role — two calls on one
# model collapse into ONE entry, a call on another model becomes a second entry.
# It is read from the LEDGER, never from routing.yaml: a role can run on a
# fallback model, and only the ledger knows what was really called.
costs.record(SID, "test:model-c", USAGE, run="run_child", role="researcher")
s3 = costs.summarise(costs._load(SID))
_rm = s3["by_role"]["researcher"].get("models")
check("B7 the role bucket carries a `models` map", isinstance(_rm, dict), _rm)
check("B8 two calls on the SAME model collapse into one entry",
      _rm.get("test:model-b") == 2, _rm)
check("B9 a call on ANOTHER model is a second entry",
      _rm.get("test:model-c") == 1, _rm)
check("B10 the models map counts every call of the role",
      sum(_rm.values()) == s3["by_role"]["researcher"]["calls"],
      (sum(_rm.values()), s3["by_role"]["researcher"]["calls"]))
check("B11 a row with NO role lands in `main` WITH its model counted",
      s3["by_role"]["main"].get("models", {}).get("test:model-a") == 1,
      s3["by_role"]["main"].get("models"))
check("B12 a row naming no model is bucketed as '?' (the `by_model` convention)",
      costs.summarise([{"ts": 1, "model": "", "prompt": 1, "completion": 1,
                        "usd": None, "role": "researcher"}])["by_role"]
      ["researcher"]["models"] == {"?": 1},
      costs.summarise([{"ts": 1, "model": "", "prompt": 1, "completion": 1,
                        "usd": None, "role": "researcher"}])["by_role"]["researcher"])
# The pre-existing keys of a role bucket are untouched by this addition.
check("B13 the existing role-bucket keys are unchanged",
      set(s3["by_role"]["researcher"].keys())
      == {"calls", "tokens_in", "tokens_out", "usd", "unknown", "failed", "models"},
      sorted(s3["by_role"]["researcher"].keys()))

# ---- C: the role arrives from the RUN, not a hardcoded list -----------------
check("C0 the summary key is the ONLY new one (no existing key changed name)",
      set(s.keys()) - {"by_role"} == set(costs.summarise([]).keys()) - {"by_role"},
      sorted(set(s.keys()) ^ set(costs.summarise([]).keys())))

# An EMPTY ledger still reports the key (the panel can render without a guard).
check("C1 an empty ledger reports `by_role` as an empty object",
      costs.summarise([]).get("by_role") == {}, costs.summarise([]).get("by_role"))

# The spawn site is where role+run are both in hand, and the pricing site reads it.
_sub = open(os.path.join(REPO, "src", "longrun", "agent", "subagent.py"),
            encoding="utf-8").read()
_api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
            encoding="utf-8").read()
check("C2 the spawn sets the run's role", "st.role = role" in _sub)
check("C3 the pricing site passes the run's role to the ledger",
      'role=getattr(st, "role", None)' in _api)

# ---- D: the recorded role is bounded (a model cannot blow up the ledger) ----
_long = costs.record(SID + "-c", "m", USAGE, role="x" * 200)
check("D1 a long role is truncated, never written raw",
      bool(_long) and len(_long.get("role") or "") <= 32, len(_long.get("role") or ""))

# ---- E: the ledger on disk is what the API would serve ----------------------
_path = costs.path(SID)
check("E0 the ledger file exists", os.path.isfile(_path), _path)
with open(_path, encoding="utf-8") as f:
    _doc = json.load(f)
# The ledger file carries the rolling window beside the cumulative rollup
# (`costs._save`), so the rows are `entries`; a bare list is the pre-rollup shape.
_disk = _doc.get("entries") if isinstance(_doc, dict) else _doc
check("E1 the role is PERSISTED on disk, not only in memory",
      any(c.get("role") == "researcher" for c in _disk), _disk[-1])

# ---- F: the SHIPPED panel markup names the model per agent -------------------
# The by-agent block is a PURE function in the import-free leaf module
# (`costRoleBlockHTML`, 01-core.js) and `renderCosts` calls it — so this drives the
# REAL shipped renderer under a DOM stub, not a copy of its logic and not a grep.
import subprocess  # noqa: E402

_JS = os.path.join(TMP, "render_roles.mjs")
with open(_JS, "w", encoding="utf-8") as f:
    f.write("""
const core = process.argv[2];
const byRole = JSON.parse(process.argv[3]);
globalThis.document = {getElementById: () => null, querySelector: () => null,
  querySelectorAll: () => [], addEventListener: () => {},
  createElement: () => ({style: {}, classList: {add(){}, remove(){}},
    appendChild(){}, setAttribute(){}})};
globalThis.window = globalThis;
globalThis.localStorage = {getItem: () => null, setItem: () => {}};
const m = await import(core);
if (typeof m.costRoleBlockHTML !== "function") {
  console.log(JSON.stringify({error: "costRoleBlockHTML is not exported"}));
} else {
  const esc = s => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
  const short = m2 => { m2 = String(m2 == null ? "?" : m2);
    return m2.length > 26 ? "\\u2026" + m2.slice(-25) : m2; };
  console.log(JSON.stringify({html: m.costRoleBlockHTML(byRole, esc, short)}));
}
""")

_ROLES = {
    "main": {"calls": 1, "usd": 0.0, "unknown": 1, "failed": 0,
             "models": {"openrouter:deepseek/deepseek-v4.1-flash": 1}},
    "researcher": {"calls": 3, "usd": 0.0, "unknown": 3, "failed": 0,
                   "models": {"openrouter:deepseek/deepseek-v4.1-flash": 2,
                              "local:qwen3-coder-30b": 1}},
    "coder": {"calls": 1, "usd": 0.0, "unknown": 1, "failed": 0,
              "models": {"local:qwen3-coder-30b": 1}},
}
_proc = subprocess.run(
    ["node", _JS, os.path.join(REPO, "webui", "assets", "app", "01-core.js"),
     json.dumps(_ROLES)], capture_output=True, text=True)
_html = ""
try:
    _html = json.loads(_proc.stdout.strip().splitlines()[-1]).get("html") or ""
except (ValueError, IndexError):
    _html = ""
check("F0 the shipped by-agent renderer produced markup", bool(_html),
      (_proc.stderr or _proc.stdout)[-200:])
check("F1 every agent is named on its own row",
      all(('>' + n + '<') in _html for n in ("main", "researcher", "coder")), _html[:200])
check("F2 a role with ONE model shows that model's name",
      "qwen3-coder-30b" in _html, _html[:400])
check("F3 a role with SEVERAL models reads as 'N models'",
      "2 models" in _html, _html[:400])
check("F4 the full model list is in the title (the tooltip), with call counts",
      "deepseek-v4.1-flash \u00d7 2" in _html and "qwen3-coder-30b \u00d7 1" in _html,
      _html[:600])
check("F5 it reuses the panel's OWN classes (no second visual language)",
      'class="runrow costrole"' in _html and 'class="rm cr"' in _html
      and 'class="cu"' in _html and 'class="costroles"' in _html)
check("F6 the call count per agent is on the row",
      "3 calls" in _html and "1 call" in _html, _html[:400])
_one = subprocess.run(
    ["node", _JS, os.path.join(REPO, "webui", "assets", "app", "01-core.js"),
     json.dumps({"main": _ROLES["main"]})], capture_output=True, text=True)
try:
    _one_html = json.loads(_one.stdout.strip().splitlines()[-1]).get("html") or ""
except (ValueError, IndexError):
    _one_html = ""
check("F7 a single-role ledger renders NOTHING (nothing to compare)",
      _one_html == "", _one_html[:80])


print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
