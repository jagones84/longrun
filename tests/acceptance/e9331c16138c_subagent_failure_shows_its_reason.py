#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — stale-verdict family: asserts verdict call shape and label text in source (run 2027-01-01_030636Z)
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
# 2027-01-01: a STEER-pending emit was added BEFORE the finished one, so a
# non-greedy `.*?summary=` matched THAT emit (no `error=` at all) and A1 failed on
# text, not behaviour. Every emit that reports a FINISHED subagent (the one with
# `ok=ok`) must carry the collected verdict as `error=`. Assert THAT.
_emits = [m.group(0) for m in re.finditer(
    r'on_event\("tool\.result"[^;]*?backend="subagent"[^;]*?summary=', src, re.S)]
check("A0 the subagent tool.result emit exists", bool(_emits))
# The FINISHED emit is the one carrying the verdict; the STEER-pending one has no
# `error=` at all. `emit` is that finished one — A2/A3 read it below.
emit = ""
for _e in _emits:
    if 'error=(str(res.get("error")' in _e:
        emit = _e
        break
check("A1 the emit passes the collected verdict as error=",
      bool(emit), (_emits[-1][-300:] if _emits else ''))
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
# 2026-12-31 (operator screenshot, session bfd5e48fdc50): the CHIP CLIP WAS
# REMOVED ON PURPOSE — the chip is the short status word (`failed`) and the WHOLE
# reason rides a wrapping `_subFailLine` row in the card body (readable on a
# phone, no hover). Pinning the old clip asserted the defect.
check("B3 the chip no longer clips the reason (it rides the fail line)",
      '"failed: " +' not in js or 'why.length > 140' not in js)
check("B3b the whole reason is written to the wrapping fail line",
      re.search(r'row\.textContent = "failed: " \+ why', js) is not None
      and re.search(r'row\.title = why', js) is not None)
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
const _subFailLine = eval("(" + grab("_subFailLine") + ")");
const _subDone = eval("(" + grab("_subDone") + ")");
// 2026-12-31: the failure reason moved OFF the chip onto a wrapping `.sub-fail`
// row seeded by `_subFailLine`, so the stub needs a card body that can hold one
// (`querySelector` for an existing row, `insertBefore`, `firstChild`).
// minimal document: `_subFailLine` creates the row with createElement.
const document = { createElement() { return { className: "", textContent: "", title: "" }; } };
function st() {
  const chip = { className: "", textContent: "", title: "" };
  const rows = [];
  const body = {
    querySelector(sel) { return sel.indexOf(".sub-fail") >= 0 ? (rows[0] || null) : null; },
    insertBefore(n) { rows.unshift(n); },
    get firstChild() { return rows[0] || null; },
  };
  const card = { querySelector(sel) { return sel === ".toolcard-body" ? body : null; } };
  return { chip: chip, kids: null, done: false, card: card, _rows: rows };
}

const out = [];
function ck(n, ok, d) { out.push(ok); console.log((ok ? "PASS " : "FAIL ") + n + (ok ? "" : " :: " + d)); }
let a = st();
_subDone(a, false, 0, "subagent truncated: termination=max_steps");
ck("R1 the CHIP is the short status word and the fail ROW names the reason",
   a.chip.textContent === "failed" && a._rows.length === 1
   && a._rows[0].textContent === "failed: subagent truncated: termination=max_steps",
   a.chip.textContent + " | " + (a._rows[0] || {}).textContent);
ck("R2 keeps the error class", a.chip.className === "tc-substat err", a.chip.className);
let b = st();
const long = "x".repeat(400);
_subDone(b, false, 0, long);
ck("R3 the whole reason rides the fail row, NOT clipped by the chip",
   b._rows.length === 1 && b._rows[0].textContent.length > 150
   && /^failed: x+$/.test(b._rows[0].textContent),
   String(b._rows.length) + ":" + String((b._rows[0] || {}).textContent || "").length);
ck("R4 the title keeps the reason whole", b.chip.title === long, String(b.chip.title.length));
let c = st();
_subDone(c, false, 0, "");
ck("R5 no reason still says failed and adds NO fail row",
   c.chip.textContent === "failed" && c._rows.length === 0,
   c.chip.textContent + " rows=" + String(c._rows.length));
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
