#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (parallel batch subagent results close the card they belong to, not the last pending card) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""f97836b19afb — parallel batch subagent results close the card they belong to, not the last pending card

WHY (operator 2026-12-14): TWO parallel batch children each stayed `working`
forever while their answers sat right below on the SAME rows. Three WebUI drops:
  A. `04-toolcards.js` `updateToolCard` picked the result's card by TOOL NAME ONLY,
     last pending (`cards.reverse().find(c => c.dataset.tool === tool)`). With two
     `subagent` cards the first result closed a SIBLING's anchor and left its own
     `pending` forever.
  B. `08-slash-send.js` `subagent.start` painted a SECOND anchor for a batch child
     (its call card carries no `subagent_id`), so the call card was orphaned.
  C. `subagent.done` read only the raw run `status` ("done" even for a `no_progress`
     cut) and never forwarded a reason to the failed chip.

The fix matches the card that CARRIES the id (`args.subagent_id`, `sj` fallback),
ADOPTS the pending call card on `subagent.start`, forwards the reason
(`_sa.error || data.error || data.summary`) and reads the frame's `ok`/`error`
with a `status` fallback. This pin is a source-level structural assertion (the
chat loop that drives `updateToolCard` needs a live model + browser) plus a node
execution of the pure `_pendingSubCall` adoption picker.

Deterministic — no model, no browser, no network.
Run: python3 tests/acceptance/f97836b19afb_parallel_batch_subagent_results_close_the_card_they_belong_to_not_the_last_pending_card.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CARDS_FILE = os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js")
SEND_FILE = os.path.join(REPO, "webui", "assets", "app", "08-slash-send.js")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:260]) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


CARDS = _read("webui", "assets", "app", "04-toolcards.js")
SEND = _read("webui", "assets", "app", "08-slash-send.js")

# ---- A: the result closes the card that carries its id ---------------------
m = re.search(r"function updateToolCard\(data, root\) \{(.*?)\nfunction ",
              CARDS, re.S)
check("A0 updateToolCard exists", m is not None)
body = m.group(1) if m else ""
check("A1 the subagent result reads its own id from args",
      'const _sid = tool === "subagent" ? String(_args0.subagent_id || "") : "";' in body,
      body[:300])
check("A2 the card is matched by data-sub === the id, not by name alone",
      "cards.find(c => c.dataset.sub === _sid)" in body, body[:300])
check("A3 `sj` is the fallback for a result raised before the id exists",
      'String(_argsObj(c._toolArgs).sj || "") === _sj' in body, body[:300])
check("A4 a non-subagent tool keeps the old last-pending name match",
      "cards.slice().reverse().find(c => c.dataset.tool === tool)" in body, body[:300])

# ---- B: no card bound to the id is left `pending` --------------------------
check("B1 a terminal verdict closes any remaining card bound to that id",
      '.toolcard.pending[data-sub="' in body and "CSS.escape(_sid)" in body,
      body[-400:])
check("B2 the safety net paints the verdict (ok / err)",
      'c.classList.add(data.ok === false ? "err" : "ok");' in body, body[-400:])

# ---- C: the reason is forwarded to the chip --------------------------------
check("C1 the subagent reason rides args first, then error, then summary",
      '_sa.error || data.error || data.summary || ""' in body, body[-500:])

# ---- D: the start frame ADOPTS the pending call card -----------------------
check("D0 the adoption picker exists", "function _pendingSubCall(goal) {" in SEND)
check("D1 it looks only at unbound subagent call cards",
      '.toolcard.pending[data-tool="subagent"]' in SEND
      and ".filter(c => !c.dataset.sub)" in SEND, "no unbound-card filter")
check("D2 subagent.start adopts it instead of painting a second anchor",
      "const reuse = _pendingSubCall(d.goal);" in SEND
      and "st = _subBind(reuse, d.subagent_id, true);" in SEND, "start does not adopt")
check("D3 it still paints its own card when there is nothing to adopt",
      'const card = toolCard("subagent",' in SEND, "no own-card fallback")

# ---- E: subagent.done reads the verdict, with a status fallback ------------
check("E1 the done frame reads ok/error and falls back to status",
      'd.ok !== undefined ? !!d.ok : (d.status !== "error" && d.status !== "failed")' in SEND,
      "done still reads status only")
check("E2 the done frame forwards the verdict reason",
      re.search(r'_subDone\(st,[^;]*d\.steps, d\.error \|\| ""', SEND, re.S) is not None,
      "done forwards no reason")

# ---- N: the adoption picker behaves (real `_pendingSubCall`, executed) ------
node = shutil.which("node") or shutil.which("nodejs")
if not node:
    check("N0 node present to execute _pendingSubCall", False, "node not found — NOT verified")
else:
    probe = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8")
    probe.write(r'''
const fs = require("fs");
const cardsSrc = fs.readFileSync(process.argv[2], "utf8");
const sendSrc = fs.readFileSync(process.argv[3], "utf8");
function grab(src, name) {
  const i = src.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = src.indexOf("{", i); k < src.length; k++) {
    if (src[k] === "{") d++;
    else if (src[k] === "}") { d--; if (!d) return src.slice(i, k + 1); }
  }
  throw new Error("unbalanced " + name);
}
const _argsObj = eval("(" + grab(cardsSrc, "_argsObj") + ")");
const _pendingSubCall = eval("(" + grab(sendSrc, "_pendingSubCall") + ")");
let _cards = [];
global.document = { querySelector: () => null, querySelectorAll: () => _cards };
function mk(sub, aim) {
  return { dataset: { sub: sub || "", tool: "subagent" }, _toolArgs: { aim: aim } };
}
const out = [];
function ck(n, ok, d) { out.push(ok); console.log((ok ? "PASS " : "FAIL ") + n + (ok ? "" : " :: " + d)); }
// prefix match wins over FIFO: the matching card is the SECOND one
_cards = [mk("", "beta"), mk("", "alpha")];
ck("N1 the card whose aim PREFIXES the goal is adopted",
   _pendingSubCall("alpha then a report") === _cards[1]);
// no prefix match -> oldest pending call card (FIFO)
_cards = [mk("", "beta"), mk("", "gamma")];
ck("N2 with no prefix match the oldest call card is taken (FIFO)",
   _pendingSubCall("delta") === _cards[0]);
// a card already bound to a child is not a call card
_cards = [mk("sub_1", "alpha")];
ck("N3 an already-bound card is not reused", _pendingSubCall("alpha") === null);
// nothing pending -> null (a harness-launched child paints its own)
_cards = [];
ck("N4 no pending call card returns null", _pendingSubCall("anything") === null);
process.exit(out.every(Boolean) ? 0 : 1);
''')
    probe.close()
    try:
        r = subprocess.run([node, probe.name, CARDS_FILE, SEND_FILE],
                           capture_output=True, text=True)
    finally:
        os.unlink(probe.name)
    for line in (r.stdout or "").splitlines():
        if line.startswith(("PASS ", "FAIL ")):
            check(line[5:].split(" ::")[0], line.startswith("PASS"), line)
    check("N0 _pendingSubCall ran without throwing", r.returncode == 0,
          ((r.stderr or "").strip()[:400] or "exit %s" % r.returncode))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
