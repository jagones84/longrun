#!/usr/bin/env python3
"""82f6e5f4207c — a steered machine notice renders as a notice, never as YOU.

2026-12-12 (operator screenshot): a job-completion notice delivered while the
session was busy arrived as a steer and painted as a YOU bubble with a steer
arrow — the operator's own words and a machine notice became indistinguishable.
The hnote guard in who() only matched "[harness] " at position 0, but the live
steer path paints who("user", "steer: " + t) FIRST, so the marker sat AFTER the
steer prefix and the guard never fired.

Locked here:
  * who() matches the harness marker on EITHER side of the steer prefix;
  * a steered machine notice renders as .hnote (kept steer arrow + gear), never
    a YOU bubble; a plain steer and a plain machine line keep their old shapes.
Deterministic, no browser. Run: python3 tests/acceptance/82f6e5f4207c_steered_harness_notice_renders_as_notice_not_you_bubble.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


with open(os.path.join(REPO, "webui", "assets", "app", "03-pwa.js")) as f:
    PWA = f.read()

# --- A: the guard matches the marker on either side of the steer prefix -----
check("A1 who() strips an optional steer prefix before matching the marker",
      '_raw.startsWith(_STEER_PFX)' in PWA and '_afterSteer.startsWith(_HM)' in PWA, "")
check("A2 a steered notice keeps BOTH marks (steer arrow + gear), never YOU",
      '(_steered ? "🎯" : "") + "⚙ " + body' in PWA, "")
check("A3 the notice still links job ids and still skips the YOU bubble",
      '_linkJobsIn(n)' in PWA and 'n.className = "hnote"' in PWA, "")

# --- B: EXECUTED (fake DOM, real who()) -------------------------------------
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
function fakeEl(log) {
  const sets = {};
  const el = new Proxy(function () {}, {
    get(t, k) {
      if (k === "__sets") return sets;
      if (k === "dataset") return {};
      return (...a) => fakeEl(log);
    },
    set(t, k, v) { sets[k] = v; return true; },
  });
  return el;
}
const created = [];
const appended = [];
global.document = { createElement: (t) => { const e = fakeEl(); created.push(e); return e; } };
global._logAppend = (n) => appended.push(n);
global._linkJobsIn = () => {};
// 2026-12-29: who() now attaches a copy button to the harness notice
// (itemCopyBtn, defined in 05-transcript.js) — stub it so the isolated
// eval of who() does not ReferenceError.
global.itemCopyBtn = () => fakeEl();
global.scroll = () => {};
global._setActiveNodeId = () => {};
global._setActiveScope = () => {};
global._turnGroupAppend = () => {};
global._turnGroupClose = () => {};
global.buildDotRail = () => {};
global._chatSearchScheduleRefresh = () => {};
eval(grab("who"));
const out = {};
let n = who("user", "🎯 steer: [harness] [tasks] job J174 FINISHED — status: done");
out.steered = { cls: n.__sets.className, text: String(n.__sets.textContent || "") };
n = who("user", "[harness] [tasks] job J174 FINISHED");
out.plain = { cls: n.__sets.className, text: String(n.__sets.textContent || "") };
console.log(JSON.stringify(out));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(js)
        jsfile = f.name
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "app", "03-pwa.js")],
                       capture_output=True, text=True, timeout=60)
    import json as _json
    try:
        J = _json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    st = (J.get("steered") or {})
    check("B1 a steered machine notice is .hnote, not a YOU bubble",
          st.get("cls") == "hnote", str(st.get("cls")))
    check("B2 it keeps the steer arrow AND the gear AND the job line",
          str(st.get("text", "")).startswith("🎯⚙ [tasks] job J174 FINISHED"),
          str(st.get("text"))[:60])
    pl = (J.get("plain") or {})
    check("B3 an unsteered machine line keeps its old notice shape",
          pl.get("cls") == "hnote" and str(pl.get("text", "")).startswith("⚙ [tasks]"),
          str(pl.get("text"))[:40])
else:
    print("SKIP B: node not available")

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
