#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (job.create refuses a placeholder aim with the exact cause and caps a session's open jobs, while) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""ff1cdd70b401 — job.create refuses a placeholder aim with the exact cause and caps a session's open jobs, while the diagnostics badge refreshes on the build-watch tick

WHY (measured live, 2026-12-26, hand-on by the operator):
  * session `architect` minted 43 jobs with aims like
    "dummy-placeholder-do-not-create-N" (J111–J185) plus evasion jobs; EVERY
    create SUCCEEDED, so the repeat caps (which need a FAILED signature) never
    fired. The guard belongs at the tool boundary.
  * the top-bar diagnostics badge kept "1 issue" after the SERVER already read
    0/0/0 — a state that clears with NO build/feed/focus signal (an MCP client
    reconnecting, `service.stale` clearing) left the badge stale.

Contract pinned here:
  A  architect._placeholder_aim_reason: a placeholder/marker-only aim is named
     with its EXACT cause; a legitimate brief containing such a word passes.
  B  architect._job_create refuses a placeholder aim (cause in `error`) BEFORE
     touching the store.
  C  architect._job_create refuses a create when the caller already holds
     `job_create_open_cap` non-terminal jobs.
  D  a legitimate aim still reaches the store (JOBS.create) and answers ok.
  E  config/tools.yaml + keepgoing.DEFAULTS carry `job_create_open_cap`.
  F  the build-watch tick refreshes the diagnostics on EVERY tick (an unchanged
     build included) — executed in node with stubs.

Deterministic: no server, no model, no network (node-only for F, skipped if absent).
Run: python3 tests/acceptance/ff1cdd70b401_job_create_refuses_a_placeholder_aim_with_the_exact_cause_and_caps_a_session_open_jobs_while_the_diagnostics_badge_refreshes_on_the_build_watch_tick.py
"""
import json
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


from longrun.agent import architect as A  # noqa: E402

# ------------------------------------------------------- A: placeholder reason
_PLACEHOLDERS = (
    "dummy-placeholder-do-not-create-7",
    "dummy ignore",
    "tbd",
    "xxx",
    "Do not create this",
    "placeholder",
)
_LEGIT = (
    "fix the rail collapse",
    "implement placeholder-aim rejection in job.create",
    "replace the dummy fixture with real data",
    "ship the feature",
    "Audit the job store for stale entries",
)
check("A1 every placeholder/label aim is refused with a reason",
      all(A._placeholder_aim_reason(x) for x in _PLACEHOLDERS),
      [x for x in _PLACEHOLDERS if not A._placeholder_aim_reason(x)])
check("A2 a legitimate brief containing such a word still passes",
      all(not A._placeholder_aim_reason(x) for x in _LEGIT),
      [(x, A._placeholder_aim_reason(x)) for x in _LEGIT
       if A._placeholder_aim_reason(x)])

# -------------------------------------------------- B: tool-boundary refusal
_rB = A._job_create({"aim": "dummy-placeholder-do-not-create-1",
                     "agents": ["A1"], "_peer_call": True})
check("B1 a placeholder aim is refused at the tool boundary, with the cause",
      _rB.get("ok") is False and "not a unit of work" in str(_rB.get("error"))
      and "placeholder" in str(_rB.get("error")).lower(), _rB)
_rB2 = A._job_create({"aim": "  ", "agents": ["A1"], "_peer_call": True})
check("B2 an empty aim is still refused", _rB2.get("ok") is False, _rB2)

# ------------------------------------------------------- C: anti-flood cap
_orig = {n: getattr(A, n) for n in
         ("_caller_agent_id", "_open_jobs_for", "_open_job_cap")}
from longrun.orchestrate import jobs as JOBS_MOD  # noqa: E402
_orig_create = JOBS_MOD.JOBS.create
try:
    A._caller_agent_id = lambda caller: "A1"
    A._open_jobs_for = lambda a, m: ["J%d" % i for i in range(12)]
    A._open_job_cap = lambda: 12
    _rC = A._job_create({"aim": "audit the job store for stale entries",
                         "agents": ["A1"], "_peer_call": True}, caller="architect")
    check("C1 a session at its open-jobs cap is refused, naming the cap",
          _rC.get("ok") is False and "open jobs" in str(_rC.get("error"))
          and "(cap 12" in str(_rC.get("error")), _rC)

    # --------------------------------------------------- D: a legit aim passes
    A._caller_agent_id = lambda caller: ""      # no assigner → the cap is inert
    A._open_job_cap = lambda: 0                 # guard off
    JOBS_MOD.JOBS.create = lambda *a, **k: {
        "ok": True, "job": {"id": "J1", "status": "created",
                            "coordinator": "A1", "agents": ["A1"]}}
    _rD = A._job_create({"aim": "audit the job store for stale entries",
                         "agents": ["A1"], "_peer_call": True})
    check("D1 a legitimate aim reaches the store and answers ok",
          _rD.get("ok") is True and str(_rD.get("stdout", "")).startswith("created job J1"),
          _rD)
finally:
    for n, fn in _orig.items():
        setattr(A, n, fn)
    JOBS_MOD.JOBS.create = _orig_create

# ------------------------------------------------------------- E: config keys
_CFG = open(os.path.join(REPO, "config/tools.yaml"), encoding="utf-8").read()
check("E1 config/tools.yaml carries job_create_open_cap",
      "job_create_open_cap: 12" in _CFG)
from longrun.plan import keepgoing as KG  # noqa: E402
check("E2 the runtime DEFAULTS carry job_create_open_cap",
      KG.DEFAULTS.get("job_create_open_cap") == 12)

# --------------------------------------- F: the badge refreshes on every tick
_SRC = open(os.path.join(REPO, "webui", "assets", "app", "15-feed.js"),
            encoding="utf-8").read()
check("F1 the refresh call sits AFTER the change-guard (unconditional per tick)",
      "if (_seen !== seen) {" in _SRC
      and _SRC.index("if (_seen !== seen) {") < _SRC.index(
          "scheduleDiagnosticsRefresh();\n      } catch (_) {}"))
if shutil.which("node"):
    js = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
function grab(name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
let refreshes = 0, intervalCb = null;
globalThis._buildWatchStarted = false;
globalThis.$ = () => ({});
// the build NEVER changes: the old code returned early on an unchanged tick.
globalThis.api = async () => ({ build: "SAME-SHELL", started_at: 12345 });
globalThis.scheduleDiagnosticsRefresh = () => { refreshes++; };
globalThis.setInterval = (fn) => { intervalCb = fn; return 1; };
globalThis.location = { reload() {} };
eval(grab("_startBuildWatch"));
_startBuildWatch();
(async () => {
  await new Promise(r => setTimeout(r, 20));   // the first _check() (boots _seen)
  await intervalCb();                          // tick 1 — build UNCHANGED
  await intervalCb();                          // tick 2 — build UNCHANGED
  console.log(JSON.stringify({ refreshes: refreshes }));
})();
"""
    import tempfile
    _fd, jspath = tempfile.mkstemp(suffix=".js")
    with os.fdopen(_fd, "w", encoding="utf-8") as fh:
        fh.write(js)
    p = subprocess.run(["node", jspath, os.path.join(
        REPO, "webui", "assets", "app", "15-feed.js")],
        capture_output=True, text=True, timeout=60)
    try:
        J = json.loads((p.stdout or "").strip() or "{}")
    except ValueError:
        J = {}
    check("F2 an UNCHANGED build tick still refreshes the badge (executed)",
          int(J.get("refreshes") or 0) >= 2, (p.stdout, p.stderr))
else:
    print("SKIP F2 node is not installed (the executed badge check cannot run here)")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
