#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (main chat and subagent thread share one prose fold builder and one card body) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""48e059e150ed — main chat and subagent thread share one prose fold builder and one card body

WHY (operator 2026-12-13: one thread style, no doubles): the main chat folded
its reasoning with `details.think` while a subagent's Thought/observation/result
used a second markup (`details.subprose-fold` + `.subprose`), and top-level tool
cards carried bare <pre> args/output while child cards used tcfold disclosures.
One style now: EVERY prose row comes from `_proseFold` (live, persisted, reload
CoT, child prose) and EVERY card carries the same tcfold pair (open at the top
level, closed inside a child). Todos, skills graphics, harness cards and tallies
are untouched.

Run: python3 tests/acceptance/48e059e150ed_main_chat_and_subagent_thread_share_one_prose_fold_builder_and_one_card_body.py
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


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


CARDS = _read("webui", "assets", "app", "04-toolcards.js")
TRANS = _read("webui", "assets", "app", "05-transcript.js")
SESS = _read("webui", "assets", "app", "10-session-actions.js")
STYLE = _read("webui", "assets", "app.css")

# --- A: one prose-fold builder ----------------------------------------------
check("A1 _proseFold exists and is shared (exported for the transcript)",
      "function _proseFold(label, text, opts)" in CARDS
      and "_proseFold," in CARDS,
      "builder missing or not exported")
check("A2 live, persisted and child prose all route through it",
      '_proseFold("Thought", "", { live: true })' in CARDS
      and '_proseFold("Thought", text)' in TRANS
      and "_proseFold(" in CARDS[CARDS.find("function _subProse("):],
      "a prose path still builds its own markup")
check("A3 the reload CoT reuses renderThink (no second markup)",
      "const t = renderThink(cot);" in SESS
      and "TOOL_SVG.thought" not in SESS,
      "reload CoT still inlines its own details")
check("A4 no second prose markup survives (only history notes name it)",
      '"subprose-fold"' not in CARDS
      and "'subprose-fold'" not in CARDS
      and ".subprose {" not in STYLE
      and ".subprose.obs" not in STYLE,
      "subprose markup or CSS still present")

# --- B: one card body ---------------------------------------------------------
check("B1 every card carries the same tcfold pair, one default each",
      CARDS.count("tcfold tcargs-fold") == 1
      and CARDS.count("tcfold tcout-fold") == 1
      and '${opts.child ? "" : " open"}' in CARDS,
      "two bodies or a missing default")
check("B2 no bare top-level args/output pres survive",
      "<pre class=\"tc-args\"></pre><pre class=\"tc-out\"></pre>" not in CARDS,
      "bare pres still present")

# --- C: one args normaliser, one tone ------------------------------------------
check("C1 the replay uses the live args normaliser (duplicate deleted)",
      "function _subArgsObj" not in CARDS and "_subArgsObj(" not in CARDS
      and "_argsObj(step.args)" in CARDS,
      "_subArgsObj still defined or called")
check("C2 the child tone rides the think row (no second typography)",
      "details.think.obs > summary" in STYLE
      and "details.think.done > summary" in STYLE,
      "obs/done tone missing")

# --- D: EXECUTED builder (shape, live dot, tone, cap) ---------------------------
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
  // 2026-12-29: _proseFold now writes `det.dataset.full` (the copy-button
  // source) — the fake element needs a dataset or the eval throws.
  return { tag: tag, children: [], _text: "", className: "", innerHTML: "",
           dataset: {},
           appendChild(c) { this.children.push(c); return c; },
           setAttribute() {},
           // 2026-12-29: the renderer attaches a copy button to <summary>
           // (itemCopyBtn) — give the fake node a summary child for it.
           querySelector(sel) {
             if (sel === "summary") return (this._sum = this._sum || {appendChild() {}});
             return null;
           } };
}
global.document = { createElement: (t) => fakeEl(t) };
// 2026-12-29: the renderer attaches a copy button (itemCopyBtn, defined in
// 05-transcript.js) — stub it for the isolated eval.
global.itemCopyBtn = () => fakeEl("button");
const TOOL_SVG = { thought: "<svg/>" };
const esc = (s) => String(s);
const _proseFold = eval("(" + grab("_proseFold") + ")");
const out = {};
const live = _proseFold("Thought", "streaming…", { live: true });
out.liveCls = live.className;
out.liveSum = live.innerHTML;
out.liveBody = live.children.length ? live.children[0].className : null;
live.children[0].textContent = "x";
const kid = _proseFold("observation", "saw it", { cls: "obs" });
out.kidCls = kid.className;
const capped = _proseFold("result", "z".repeat(1500), { maxLen: 1400 });
out.capLen = capped.children.length ? String(capped.children[0].textContent).length : -1;
console.log(JSON.stringify(out));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False) as f:
        f.write(js)
        jsfile = f.name
    p = subprocess.run(["node", jsfile,
                        os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")],
                       capture_output=True, text=True, timeout=60)
    try:
        J = json.loads(p.stdout.strip() or "{}")
    except ValueError:
        J = {}
    check("D0 the harness ran", "liveCls" in J, (p.stderr or p.stdout)[:160])
    check("D1 a live fold is a think row with the pulsing dot",
          J.get("liveCls") == "think live" and "tdot" in str(J.get("liveSum", "")),
          str(J.get("liveCls")))
    check("D2 the summary names the prose with the thought glyph",
          "Thought" in str(J.get("liveSum", "")) and "tc-ic" in str(J.get("liveSum", "")),
          str(J.get("liveSum"))[:100])
    check("D3 a child observation rides the think row with the obs tone",
          J.get("kidCls") == "think obs", str(J.get("kidCls")))
    check("D4 the body is the shared .t node, capped for replayed prose",
          J.get("liveBody") == "t" and J.get("capLen") == 1401,
          str(J.get("liveBody")) + "/" + str(J.get("capLen")))
else:
    print("SKIP D: node not available")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
