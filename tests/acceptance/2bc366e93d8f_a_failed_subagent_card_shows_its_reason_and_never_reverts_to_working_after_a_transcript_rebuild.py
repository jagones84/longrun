#!/usr/bin/env python3
"""2bc366e93d8f — a failed subagent card shows its reason, live AND after a rebuild

WHY (operator, 2026-12-16, screenshot of session `architect`): two `subagent`
cards sat on the chip `WORKING` for a child the backend had ALREADY refused
(`role 'coder' requires a worktree hint`), and no error text was visible in the
card body either — the operator could not tell a dead delegation from a live one.

Two independent defects in `webui/assets/app/04-toolcards.js`:

  A. `_subBind` REUSES the sticky `SUB_STATE[sid]` (so a late frame after a
     rebuild cannot re-open a finished child) while building a FRESH chip
     (`working`) on the freshly replayed card. `_subDone` then early-returns on
     `st.done` — so the rebuilt card is painted `working` and NO later frame can
     ever close it. Every transcript rebuild (`loadHistory` -> `_paintHistoryStart`
     empties `#log`) leaves every finished child reading `WORKING` again.

  B. `updateToolCard` writes the output fold from
     `data.output || data.stdout || data.result || ""` only. A REFUSED spawn
     (`agent.py` emit) carries `error=` and an EMPTY output, so the card body
     stays blank: the one piece of text the operator needs is on a field the
     renderer never reads.

Proof: static pins over the shipped JS + a node execution of the extracted
`_subBind` / `_subDone` pair reproducing the rebuild (no browser, no model).

Run: python3 tests/acceptance/2bc366e93d8f_a_failed_subagent_card_shows_its_reason_and_never_reverts_to_working_after_a_transcript_rebuild.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CARDS = os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


js = open(CARDS, encoding="utf-8").read()

# --- A: the rebuilt card must be painted from the sticky verdict ----------
check("A1 _subDone records the verdict on the sticky state",
      re.search(r'st\.verdict\s*=\s*\{', js) is not None)
check("A2 _subBind replays a finished child's verdict on the freshly bound card",
      re.search(r'if \(st\.done && st\.verdict\)', js) is not None
      and re.search(r'st\.done = false;\s*\n\s*_subDone\(st, v\.ok, v\.steps, v\.why\)', js)
      is not None,
      "_subBind does not replay the sticky verdict through _subDone")
check("A3 the chip label still has ONE writer (no second label copy)",
      js.count('"failed: " +') == 1)

# --- B: the error text reaches the card body ------------------------------
check("B1 the output fold falls back to error when there is no output",
      re.search(r'const body = data\.output \|\| data\.stdout \|\| data\.result\s*'
                r'\|\| data\.error \|\| ""', js) is not None)

# --- executed: the rebuild defect is reproduced and fixed -----------------
node = shutil.which("node") or shutil.which("nodejs")
if not node:
    check("C0 node present to execute _subBind/_subDone", False,
          "node not found — NOT verified")
else:
    probe = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                        encoding="utf-8")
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
function el(tag) {
  return { tag, className: "", innerHTML: "", textContent: "", title: "",
    dataset: {}, children: [], open: false,
    classList: { add() {}, remove() {} }, style: {},
    get firstChild() { return this.children[0] || null; },
    querySelector() { return null; }, querySelectorAll() { return []; },
    appendChild(c) { this.children.push(c); }, insertBefore(c) { this.children.unshift(c); },
    setAttribute() {}, addEventListener() {} };
}
function mkCard() {
  const card = el("div");
  card._body = el("div");
  card._kids = el("div"); card._kids.className = "subagent-kids";
  card._head = el("div");
  card._head.appendChild = (c) => { card._head.children.push(c); };
  card.querySelector = (sel) => {
    if (sel === ".toolcard-body") return card._body;
    if (sel === ".tc-substat") {
      // a real card only HAS a chip once _subBind created and appended one
      return card._head.children.find(c => String(c.className).indexOf("tc-substat") === 0) || null;
    }
    if (sel === ".toolcard-head") return card._head;
    if (sel === ".tc-toggle") return el("button");
    return null;
  };
  card._body.querySelector = (sel) => {
    if (sel === ".subagent-kids") return card._kids;
    if (sel === ":scope > .sub-fail") {
      return card._body.children.find(c => c.className === "sub-fail") || null;
    }
    return null;
  };
  return card;
}
const document = { createElement: (t) => el(t) };
const SUB_STATE = Object.create(null);
const _subStatus = eval("(" + grab("_subStatus") + ")");
const _subFailLine = eval("(" + grab("_subFailLine") + ")");
const _subDone = eval("(" + grab("_subDone") + ")");
const _subBind = eval("(" + grab("_subBind") + ")");
const failRowOf = (card) => card._body.children.find(c => c.className === "sub-fail") || null;
const out = [];
function ck(n, ok, d) { out.push(ok); console.log((ok ? "PASS " : "FAIL ") + n + (ok ? "" : " :: " + d)); }

const chipOf = (card) => card.querySelector(".tc-substat");

// live: bind, then the backend's verdict arrives
const a = mkCard();
const stA = _subBind(a, "sub_x", true);
ck("C0 the live bind creates the working chip",
   !!chipOf(a) && chipOf(a).textContent === "working", chipOf(a) && chipOf(a).textContent);
_subDone(stA, false, 0, "role 'coder' requires a worktree hint");
// 2026-12-31 (operator screenshot): the chip is the short status word and the
// WHOLE reason rides a wrapping .sub-fail row in the card body (a phone has no
// hover for the title). The reason must still be ON the card, not lost.
ck("C1 live chip reads the short status word",
   chipOf(a).textContent === "failed", chipOf(a).textContent);
ck("C1b the live card body carries the WHOLE reason in a .sub-fail row",
   !!failRowOf(a) && failRowOf(a).textContent.indexOf("role 'coder' requires a worktree hint") >= 0,
   failRowOf(a) && failRowOf(a).textContent);
ck("C2 live chip carries the error class", chipOf(a).className === "tc-substat err", chipOf(a).className);

// reload: the transcript is rebuilt and the SAME sid binds a NEW card
const b = mkCard();
const stB = _subBind(b, "sub_x", false);
ck("C3 the rebuilt card does NOT read 'working'",
   !!chipOf(b) && chipOf(b).textContent !== "working" && chipOf(b).textContent !== "",
   chipOf(b) && chipOf(b).textContent);
ck("C4 the rebuilt card keeps the reason (in the .sub-fail row)",
   !!failRowOf(b) && failRowOf(b).textContent.indexOf("role 'coder' requires a worktree hint") >= 0,
   failRowOf(b) && failRowOf(b).textContent);
ck("C5 the rebuilt chip carries the error class", chipOf(b).className === "tc-substat err", chipOf(b).className);
ck("C6 the full reason stays in the tooltip",
   chipOf(b).title === "role 'coder' requires a worktree hint", chipOf(b).title);
ck("C7 one sticky state per sid (reuse, not a second copy)", stA === stB);

// a SUCCESSFUL child that is rebuilt keeps its done chip
const c = mkCard();
const stC = _subBind(c, "sub_y", true);
_subDone(stC, true, 7, "");
const d = mkCard();
_subBind(d, "sub_y", false);
ck("C8 a rebuilt successful child still reads done",
   /^done/.test(chipOf(d).textContent) && chipOf(d).className === "tc-substat done",
   chipOf(d).textContent + " / " + chipOf(d).className);

// a still-running child that is rebuilt keeps the live chip
const e = mkCard();
_subBind(e, "sub_z", true);
const f = mkCard();
_subBind(f, "sub_z", false);
ck("C9 a rebuilt RUNNING child still reads working",
   chipOf(f).textContent === "working" && chipOf(f).className === "tc-substat live",
   chipOf(f).textContent + " / " + chipOf(f).className);
process.exit(out.every(Boolean) ? 0 : 1);
''')
    probe.close()
    r = subprocess.run([node, probe.name, CARDS], capture_output=True, text=True)
    for line in (r.stdout or "").splitlines():
        if line.startswith(("PASS ", "FAIL ")):
            check(line[5:].split(" ::")[0], line.startswith("PASS"), line)
    check("C10 the probe ran without throwing", r.returncode == 0,
          ((r.stderr or "").strip()[:400] or "exit %s" % r.returncode))
    os.unlink(probe.name)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
