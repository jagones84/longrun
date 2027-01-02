#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (agentcall completion notice renders as a collapsible job card, not a flex-row hnote) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""644551036a2b — agentcall completion notice renders as a collapsible job card, not a flex-row hnote

WHY (measured 2026-12-13, operator screenshot): a finished AgentCall job
arrives as a steered notice ("[harness] [tasks] job J208 FINISHED — status:
done" + Aim + workers + Delivery, ~500 chars + J-chips) and who() stuffed it
into `.hnote` — a one-line flex ROW. Every text run and every J-chip became a
squeezed flex item: the completion rendered as three one-word-per-line
columns. The fix: long notices go through `_jobNotice` (one collapsible
`details.hnote-job` card, one row per worker); one-liners keep the hnote.

Run: python3 tests/acceptance/644551036a2b_agentcall_completion_notice_renders_as_a_collapsible_job_card_not_a_flex_row_hnote.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(os.path.join(REPO, "webui", "assets", "app", "01-core.js")) as f:
    CORE = f.read()
with open(os.path.join(REPO, "webui", "assets", "app", "03-pwa.js")) as f:
    PWA = f.read()
with open(os.path.join(REPO, "webui", "assets", "app.css")) as f:
    STYLE = f.read()

# --- A: the routing + the builder exist where they must -------------------
check("A1 who() tries the job card before the one-line hnote",
      "_jobNotice(" in PWA and 'const card = _jobNotice(' in PWA
      and PWA.index("_jobNotice(") < PWA.index('n.className = "hnote"'),
      "who() never reaches _jobNotice")
check("A2 the builder is the import-free leaf's, shared by import",
      "function _jobNotice(prefix, body)" in CORE
      and "_jobNotice," in CORE and "_jobNotice}" in PWA,
      "builder missing or not wired")
check("A3 short notices keep the old one-line hnote shape",
      'n.className = "hnote"' in PWA and '_linkJobsIn(n)' in PWA,
      "hnote fallback gone")
check("A4 the card is a column layout, never a flex row",
      ".hnote-job-b { display: flex; flex-direction: column;" in STYLE
      and ".hnote-job > summary" in STYLE,
      "notice card CSS missing")

# --- B: EXECUTED (real _jobNotice under a capable DOM stub) ---------------
BANNER = ("[tasks] job J208 FINISHED \u2014 status: done\n"
          "Aim: Read-only probe: run `echo j208-bridge-test` once, then reply "
          "with its output verbatim and stop. Do not edit anything.\n"
          "Open the job thread: J208.\n"
          "Delivery: this notice is queued/steered into your running turn if "
          "you are busy, else it starts a new turn (see its mode on the job record).\n"
          "A121 (done): J208.1 read-only probe complete (A121 \u2192 A1): "
          "`echo j208-bridge-test` ran once, exit=0, output "
          "\"j208-bridge-test\", nothing edited. STATUS: DONE")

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
function fakeEl(tag) {
  return { tag: tag, children: [], _text: "", className: "", dataset: {},
           appendChild(c) { this.children.push(c); return c; },
           setAttribute() {}, querySelectorAll() { return []; },
           set textContent(v) { this._text = String(v); },
           get textContent() { return this._text; } };
}
global.document = { createElement: (t) => fakeEl(t) };
const out = {};
const _jobNotice = eval("(" + grab("_jobNotice") + ")");
const banner = process.argv[3];
const det = _jobNotice("\u{1F3AF}\u2699 ", banner);
out.card = det ? det.className : null;
out.open = det ? !!det.open : null;
const flat = (e) => (e._text || "") + "|" + (e.children || []).map(flat).join("|");
out.text = det ? flat(det).slice(0, 400) : "";
const sums = [];
(function walk(e) { if (!e) return; if (e.className === "hnote-job-h") sums.push(e._text);
  (e.children || []).forEach(walk); })(det);
out.summary = sums.length ? sums[0] : "";
const sh = _jobNotice("x", "short one-line notice");
out.shortNull = (sh === null);
const other = _jobNotice("", "a long notice\nwith several lines\nbut no job record in it\nfourth\nfifth");
out.other = other ? other.className : null;
console.log(JSON.stringify(out));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(js)
        jsfile = f.name
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "app", "01-core.js"),
                        BANNER],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("B0 the harness ran", bool(J.get("card") or J.get("shortNull") is not None),
          (p.stderr or p.stdout)[:160])
    check("B1 a FINISHED banner becomes an open job card, not a flex div",
          J.get("card") == "hnote-job" and J.get("open") is True,
          str(J.get("card")))
    check("B2 the summary names job, verdict and worker count",
          "J208" in str(J.get("summary", "")) and "done" in str(J.get("summary", ""))
          and "1 worker" in str(J.get("summary", "")),
          str(J.get("summary"))[:100])
    check("B3 aim and the worker row survive inside the card",
          "Read-only probe" in str(J.get("text", ""))
          and "A121 \u00b7 done" in str(J.get("text", "")),
          str(J.get("text"))[:120])
    check("B4 a short one-liner still returns null (keeps the hnote)",
          J.get("shortNull") is True, str(J.get("shortNull")))
    check("B5 a long non-job notice still folds (never a flex row)",
          J.get("other") == "hnote-job", str(J.get("other")))
else:
    print("SKIP B: node not available")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
