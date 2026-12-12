#!/usr/bin/env python3
"""e9331c16138c — a failed subagent card shows its reason

WHY (operator: a failed child card *"tells me nothing, it just says failed"*):
the backend HAD the verdict — `subagent.collect()` returns
`error="subagent truncated: termination=max_steps"` / `"subagent reported NOT
DONE: ..."` — and it never reached the card. Two independent drops:

  A. `src/longrun/agent/agent.py` emitted the subagent `tool.result` AND
     persisted the card with `output=` + a FIXED `summary="... error"`, so the
     reason key was absent from the frame and from `sess["tool_cards"]`.
  B. `webui/assets/app/04-toolcards.js` `_subDone(st, ok, steps)` painted the
     literal word `failed`; it could not render a reason it never received.

Both halves are pinned STATICALLY here (no model, no browser): the emit lives
inside a 10k-line chat loop that needs a live model to reach, so the check is a
source assertion over the shipped files. A cheap node execution of the extracted
`_subDone` proves the label/title split too.

Run: python3 tests/acceptance/e9331c16138c_subagent_failure_shows_its_reason.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENT = os.path.join(REPO, "src", "longrun", "agent", "agent.py")
CARDS = os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


src = open(AGENT, encoding="utf-8").read()
js = open(CARDS, encoding="utf-8").read()

# --- A: the LIVE frame carries the collected verdict ---------------------
# Scope every assertion to the one call bound by `backend="subagent"`, so an
# unrelated `error=` elsewhere in agent.py cannot satisfy the pin.
m = re.search(r'on_event\("tool\.result".*?backend="subagent".*?\n\s*summary=', src, re.S)
check("A0 the subagent tool.result emit exists", m is not None)
emit = m.group(0) if m else ""
check("A1 the emit passes the collected verdict as error=",
      'error=(str(res.get("error")' in emit, emit[-300:])
check("A2 the reason is bounded, not a whole traceback",
      "[:300]" in emit, emit[-300:])
check("A3 no reason emits None, never the string 'None'",
      "or None)" in emit, emit[-300:])

# --- A': the PERSISTED card carries it too (survives a reload) -----------
p = re.search(r'persist_tool_card\(sess, "subagent", ok,.*?\n\s*backend="subagent"', src, re.S)
check("A4 the persisted subagent card exists", p is not None)
persist = p.group(0) if p else ""
check("A5 the persisted card keeps the same reason",
      'error=(str(res.get("error")' in persist, persist[-300:])
check("A6 persist_tool_card really accepts error=",
      re.search(r'def persist_tool_card\([^)]*error=',
                open(os.path.join(REPO, "src", "longrun", "memory", "stores.py"),
                     encoding="utf-8").read(), re.S) is not None)

# --- B: the card RENDERS it ---------------------------------------------
check("B1 _subDone takes a reason parameter",
      re.search(r'function _subDone\(st, ok, steps, reason\)', js) is not None)
check("B2 the label is 'failed: ' + reason",
      '"failed: " +' in js)
check("B3 the label clips at 140 chars with an ellipsis",
      re.search(r'why\.length > 140 \? why\.slice\(0, 140\) \+ "\\u2026"', js) is not None)
check("B4 the full reason goes to the tooltip",
      re.search(r'st\.chip\.title = why', js) is not None)
check("B5 the result frame forwards error (or summary) into _subDone",
      re.search(r'_subDone\(kid, d\.ok !== false, 0, d\.error \|\| d\.summary \|\| ""\)', js)
      is not None)
check("B6 the reloaded card forwards it too",
      re.search(r'_subDone\(st, data\.ok !== false,[^;]*data\.error \|\| data\.summary', js, re.S)
      is not None)

# --- B executed: label clipped, title whole ------------------------------
node = shutil.which("node") or shutil.which("nodejs")
if not node:
    check("B7 node present to execute _subDone", False, "node not found — NOT verified")
else:
    probe = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8")
    probe.write(r'''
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
  throw new Error("unbalanced " + name);
}
const _subStatus = eval("(" + grab("_subStatus") + ")");
const _subDone = eval("(" + grab("_subDone") + ")");
function st() { const chip = { className: "", textContent: "", title: "" };
  return { chip: chip, kids: null, done: false }; }
const out = [];
function ck(n, ok, d) { out.push(ok); console.log((ok ? "PASS " : "FAIL ") + n + (ok ? "" : " :: " + d)); }
let a = st();
_subDone(a, false, 0, "subagent truncated: termination=max_steps");
ck("R1 the chip names the reason", a.chip.textContent === "failed: subagent truncated: termination=max_steps", a.chip.textContent);
ck("R2 keeps the error class", a.chip.className === "tc-substat err", a.chip.className);
let b = st();
const long = "x".repeat(400);
_subDone(b, false, 0, long);
ck("R3 the label is clipped with an ellipsis", b.chip.textContent.length <= 150 && /\u2026$/.test(b.chip.textContent), String(b.chip.textContent.length));
ck("R4 the title keeps the reason whole", b.chip.title === long, String(b.chip.title.length));
let c = st();
_subDone(c, false, 0, "");
ck("R5 no reason still says failed", c.chip.textContent === "failed", c.chip.textContent);
let d = st();
_subDone(d, true, 7, "");
ck("R6 success is unchanged", d.chip.textContent === "done \u00b7 7 steps", d.chip.textContent);
process.exit(out.every(Boolean) ? 0 : 1);
''')
    probe.close()
    try:
        r = subprocess.run([node, probe.name, CARDS], capture_output=True, text=True)
    finally:
        os.unlink(probe.name)
    for line in (r.stdout or "").splitlines():
        if line.startswith(("PASS ", "FAIL ")):
            check(line[5:].split(" ::")[0], line.startswith("PASS"), line)
    check("R0 _subDone ran without throwing", r.returncode == 0,
          ((r.stderr or "").strip()[:400] or "exit %s" % r.returncode))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
