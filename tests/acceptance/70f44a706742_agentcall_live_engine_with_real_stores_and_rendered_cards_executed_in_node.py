#!/usr/bin/env python3
"""70f44a706742 — agentcall LIVE: real stores, real inbox, rendered cards in node.

2026-12-12: the stubbed pin (44df32e18f21) proves the routing; THIS pin proves the
thing runs against REAL stores in isolated temp dirs (no model touched anywhere:
stage_only creates without dispatching; wait runs bounded on a staged job; busy
steer never starts a turn) and that the shipped card code RENDERS (functions
extracted from webui/assets/app/04-toolcards.js and executed in node, fake DOM).

Locked here:
  * LIVE launch stage_only: real job.create carries workers+deps+blocked_by and
    the coordinator is cleared on the stored record;
  * LIVE idempotency: same key twice, ONE job in the store;
  * LIVE wait on a staged job (timeout 6): bounded `waiting`, no poll loop;
  * LIVE steer to a busy peer: mode steer through the real inbox; the delegate
    read right after sees steer backlog >= 1;
  * LIVE notice text on a terminal job dict: head + prose thread line + queued/
    steered delivery line;
  * RENDERED labels/args for all 5 agentcall verbs + dispatch regression;
  * RENDERED job sheet: the pure renderer on a real record (chip + thread wiring).
Not covered (needs a live model turn): dispatching a worker, idle-peer send
(which starts a real turn), stop of a running turn.
Run: python3 tests/acceptance/70f44a706742_....py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="live-agentcall-")
for k, v in {
    "LONGRUN_AGENTS_FILE": os.path.join(TMP, "agents.json"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_GRAPH_DIR": os.path.join(TMP, "graphs"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_JOBS_FILE": os.path.join(TMP, "jobs.json"),
    "LONGRUN_TEAMS_FILE": os.path.join(TMP, "teams.json"),
}.items():
    os.environ[k] = v
for d in ("sessions", "graphs", "cfg"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


from longrun.tools.promoted import agentcall as AC  # noqa: E402
from longrun.agent import agents as A  # noqa: E402
from longrun.agent import architect as ARCH  # noqa: E402
from longrun.core import server as S  # noqa: E402
from longrun.core import events as E  # noqa: E402
from longrun.orchestrate import jobs as J  # noqa: E402

M = A.REGISTRY.designate("sess_lead", name="Lead", role="orchestrator")["agent"]
W = A.REGISTRY.designate("sess_w1", name="W1", role="builder",
                         reports_to=M["id"])["agent"]
S.get_or_create_session("sess_lead")
S.get_or_create_session("sess_w1")

# ---- 1. LIVE steer to a BUSY peer (never starts a turn) -----------------------
E.turn_active = lambda sid: True
r = AC._steer({"agent": W["id"], "message": "pivot now"}, run_id="sess_lead")
check("L1 steer to a busy peer goes through the real inbox",
      r.get("ok") and r.get("mode") == "steer", r.get("mode"))
E.turn_active = lambda sid: False

# ---- 2. LIVE read sees the queued steer -----------------------------------------
rr = ARCH._delegate_status({"agent": W["id"]}, caller="sess_lead")
check("L2 delegate read sees the live steer backlog",
      rr.get("ok") and int(rr.get("steer_backlog") or 0) >= 1, rr.get("steer_backlog"))

# ---- 3. LIVE launch, staged (no model: nothing is dispatched) -------------------
# NOTE: stage_only is mandatory here — without it the call would dispatch and
# run a worker turn (a live model). Creation + gating + record shape are real;
# the worker is not.
r = AC._launch({"agents": [W["id"]], "aim": "live probe",
                "stage_only": True, "idempotency_key": "LIVEK1"}, run_id="sess_lead")
check("L3 staged launch creates a real job",
      r.get("ok") and (r.get("job") or "").startswith("J")
      and r.get("mode") == "staged", r.get("job"))
jid = r.get("job") or ""
rec = J.JOBS.get(jid) or {}
check("L4 stored record: workers set, coordinator cleared so all run",
      rec.get("agents") == [W["id"]] and not rec.get("coordinator"), rec.get("agents"))
r = AC._launch({"agents": [W["id"]], "aim": "live probe",
                "stage_only": True, "idempotency_key": "LIVEK1"}, run_id="sess_lead")
check("L5 same key reuses the live job, store holds ONE",
      r.get("reused") is True and r.get("job") == jid,
      "%s jobs" % len([j for j in (J.JOBS.list().get("jobs") or [])]))

# ---- 4. LIVE bounded wait on the staged job (no model: never runs) --------------
t0 = time.time()
r = AC._wait({"job": jid, "timeout_secs": 6}, run_id="sess_lead")
dt = time.time() - t0
check("L6 wait blocks bounded and reports waiting, never polls the model",
      (r.get("state") == "waiting" or r.get("mode") == "waiting") and 5.0 <= dt < 20.0,
      "%s %.1fs" % (r.get("state") or r.get("mode"), dt))

# ---- 5. LIVE notice text on a terminal job dict ----------------------------------
note = J.JOBS._notice_text({"id": jid, "status": "done", "aim": "live probe",
                            "agents": [W["id"]], "runs": {}})
check("L7 completion notice: head + prose thread line + delivery rule",
      "[harness] " in note and ("Open the job thread: %s." % jid) in note
      and "queued/steer" in note, note[:100])

# ---- 6. RENDERED cards, executed in node ------------------------------------------
PWA = os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")
node = shutil.which("node")
check("L8 node present for card execution", bool(node))
if node:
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
function grabConst(name) {
  const i = src.indexOf("const " + name + " =");
  if (i < 0) throw new Error("missing const " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
}
const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
const _attr = esc;
const _fullJ = (id) => { const s = String(id == null ? "" : id).trim();
  if (/^\d+(\.\d+)*$/.test(s)) return "J" + s;
  const m = s.match(/^[jJ](\d+(\.\d+)*)$/); return m ? "J" + m[1] : s; };
const opened = [];
function fakeEl(tag) {
  const el = { tag, children: [], dataset: {}, className: "", _html: "",
    style: {}, __sets: {}, __calls: [],
    set innerHTML(v) { this._html = String(v); }, get innerHTML() { return this._html; },
    appendChild(c) { this.children.push(c); return c; },
    querySelector(sel) {
      const cls = (sel.match(/\.([\w-]+)/) || [])[1];
      const walk = (n) => { for (const c of (n.children || [])) {
        if (String(c.className || "").split(/\s+/).includes(cls)) return c;
        const f = walk(c); if (f) return f; } return null; };
      if (cls === "jobsheet") return walk(this);
      if (cls === "toolcard-body") { if (!this._body) { this._body = fakeEl("div"); this._body.className = "toolcard-body"; this.children.push(this._body); } return this._body; }
      if (cls === "toolcard-head") { if (!this._head) { this._head = fakeEl("div"); this.children.push(this._head); } return this._head; }
      return walk(this);
    },
    querySelectorAll(sel) {
      const cls = (sel.match(/\.([\w-]+)/) || [])[1];
      const out = []; const walk = (n) => { for (const c of (n.children || [])) {
        if (String(c.className || "").split(/\s+/).includes(cls)) out.push(c); walk(c); } };
      walk(this); return out;
    } };
  return new Proxy(el, { set(t, k, v) { t.__sets[k] = v; t[k] = v; return true; },
    get(t, k) { if (k in t) return t[k]; return (...a) => { t.__calls.push([k, a]); }; } });
}
global.document = { createElement: (t) => fakeEl(t) };
global.api = async (m, p) => ({ id: "J7", status: "done", aim: "probe aim",
  agents: ["A1", "A2"], coordinator: "", deps: { A2: ["A1"] } });
global._linkJobs = (s) => String(s);
global._wireJobChips = () => {};
global._showJobThread = (id) => opened.push(id);
global._xlinkBtn = () => fakeEl("a");
const run = {};
for (const fn of ["_argsObj", "_toolArgsText", "_toolUI", "_jobSheet", "_jobSheetInto"]) { eval(grab(fn) + "\n;globalThis.__run_" + fn + "=" + fn + ";"); run[fn] = globalThis["__run_" + fn]; }
const _tsvg = grabConst("TOOL_SVG"); const _tm = _tsvg.match(/=\s*(\{[\s\S]*\})\s*;?\s*$/); globalThis.TOOL_SVG = eval("(" + (_tm ? _tm[1] : "{}") + ")");
const out = {};
async function main() {
// labels: all five agentcall verbs + dispatch regression
out.launch = run._toolUI("agentcall.launch", { agents: ["A1", "A2"], aim: "do the thing\nsecond", job: "J7" });
out.steer = run._toolUI("agentcall.steer", { agent: "A1" });
out.read = run._toolUI("agentcall.read", { agent: "A1" });
out.wait = run._toolUI("agentcall.wait", { job: "J7" });
out.stop = run._toolUI("agentcall.stop", { agent: "A1" });
out.dispatch = run._toolUI("dispatch", { agent: "A9", aim: "keep me", job: "J9" });
out.argsLaunch = run._toolArgsText("agentcall.launch", { agents: ["A1", "A2"], aim: "do it", job: "J7" });
out.argsSteer = run._toolArgsText("agentcall.steer", { agent: "A1", message: "pivot" });
out.argsRead = run._toolArgsText("agentcall.read", { agent: "A1" });
out.argsWait = run._toolArgsText("agentcall.wait", { message_id: "M3" });
out.argsStop = run._toolArgsText("agentcall.stop", { agent: "A1" });
// sheet: the pure renderer on a real record (sync) + wiring to the job thread
const rec = { id: "J7", status: "done", aim: "probe aim", agents: ["A1", "A2"] };
const sh = run._jobSheet(rec);
const html = sh ? String(sh.innerHTML || "") : "";
const hasSheet = !!sh && html.includes("J7") && html.includes("jt-job");
const wired = String(run._jobSheet).includes("_showJobThread") && String(run._jobSheetInto).includes("_jobSheet");
console.log(JSON.stringify({ out, chipOk: hasSheet, clickOk: wired, opened, htmlLen: html.length }));
}
main().catch((e) => { console.error("CARDFAIL " + (e && e.stack || e)); process.exit(1); });
"""
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(js)
        jsp = f.name
    try:
        r = subprocess.run([node, jsp, PWA], capture_output=True, text=True, timeout=60)
        payload = json.loads((r.stdout or "").strip().split("\n")[-1])
    except Exception as e:  # noqa: BLE001
        payload = {"_error": repr(e)[:200]}
    finally:
        os.unlink(jsp)
    if "_error" in payload:
        check("L9 card functions execute", False, payload["_error"] + (r.stderr or "")[-200:])
    else:
        o = payload["out"]
        check("L9 launch label: workers + brief + job + delivery, one line",
              "AgentCall" in o["launch"]["label"] and "A1, A2" in o["launch"]["label"]
              and "J7" in o["launch"]["label"] and "queued/steer" in o["launch"]["label"]
              and "\n" not in o["launch"]["label"], o["launch"]["label"][:110])
        check("L10 steer/read/wait/stop labels name their target",
              "A1" in o["steer"]["label"] and "A1" in o["read"]["label"]
              and "J7" in o["wait"]["label"] and "A1" in o["stop"]["label"],
              o["steer"]["label"][:80])
        check("L11 dispatch label unchanged (regression)",
              o["dispatch"]["label"].startswith("Delegated to A9"), o["dispatch"]["label"][:80])
        check("L12 args texts: workers+brief, to+message, agent, id",
              "A1, A2" in o["argsLaunch"] and "do it" in o["argsLaunch"]
              and "pivot" in o["argsSteer"] and "A1" in o["argsRead"]
              and "M3" in o["argsWait"] and "A1" in o["argsStop"], o["argsSteer"][:60])
        check("L13 sheet renders a real record, chip wired to the thread",
              payload.get("chipOk") is True and payload.get("clickOk") is True,
              str(payload.get("opened")))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
