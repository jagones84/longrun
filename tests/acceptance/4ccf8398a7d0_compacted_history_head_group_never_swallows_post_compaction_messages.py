#!/usr/bin/env python3
"""4ccf8398a7d0 — the compacted-history head group never swallows post-compaction rows

WHY (operator, 2026-12-31): "Compaction chat thread inglobe also the post
compaction clicking it hides also the post compaction threads in chat".

`_headGroup` (the collapsible "compacted history" wrapper opened by the
compaction summary) leaves `_turnGroup` pointing at the head `<details>`. Every
append path — `_turnGroupAppend` (steered user rows), `_logAppend` (assistant /
harness rows) and `_seqAppend` (tool batches) — routes into
`_turnGroupKids()`, so anything that arrives while the head is still the active
group lands INSIDE the foldable head. Clicking the head closed then hides
post-compaction messages that were never part of the compacted history.

The boundary, per JAG-486's own comment: the head group holds ONLY the summary,
the retained answer and the `compact` marker. The first real user turn closes
it. This pin drives the REAL grouping functions (extracted from
`02-chat-todos.js`) in a minimal DOM stub and asserts:
  A. a steered user row after the head opens is NOT nested in the head;
  B. an assistant row appended while the head is active is NOT nested in the head;
  C. the head's own rows (summary, retained answer, marker) DO land inside it;
  D. a normal (non-head) turn group still collects its rows (no regression).

Run: python3 tests/acceptance/4ccf8398a7d0_compacted_history_head_group_never_swallows_post_compaction_messages.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "webui", "assets", "app", "02-chat-todos.js")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _extract(src, name):
    """The full text of `function name(...) { ... }` (brace-matched)."""
    m = re.search(r"function %s\b" % re.escape(name), src)
    if not m:
        return ""
    i = src.index("{", m.start())
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[m.start():j + 1]
    return ""


with open(SRC, encoding="utf-8") as f:
    CHAT = f.read()

FUNCS = ["_logParent", "_turnGroupKids", "_turnGroupClose", "_turnGroupMeta", "_turnGroupPaint",
         "_turnGroupNew", "_turnGroupAppend", "_logAppend", "_headGroup",
         "_headGroupClose", "_seqAppend", "_seqPaint", "_seqLabel", "_seqKindLabel"]
EXTRACTED = {n: _extract(CHAT, n) for n in FUNCS}
for n in ("_turnGroupKids", "_turnGroupClose", "_turnGroupNew", "_turnGroupAppend",
          "_logAppend", "_headGroup", "_seqAppend"):
    check("S0 extracted %s from 02-chat-todos.js" % n, bool(EXTRACTED[n]))

HARNESS = r'''
class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.parentNode = null;
    this.className = ""; this.dataset = {}; this._chapter = null;
    this.classList = {
      _s: new Set(),
      contains: (c) => this.classList._s.has(c),
      add: (c) => this.classList._s.add(c),
      toggle: (c, f) => { if (f === undefined ? !this.classList._s.has(c) : f) this.classList._s.add(c); else this.classList._s.delete(c); },
    };
    this._html = ""; this.textContent = ""; this.hidden = false; this.open = false;
    this.isConnected = true;
  }
  set className(v) { this._cn = v; if (!this.classList) this.classList = { _s: new Set() }; this.classList._s = new Set(String(v).split(/\s+/).filter(Boolean)); }
  get className() { return this._cn || ""; }
  set innerHTML(v) {
    this._html = v;
    this.children = [];
    const mk = (sel, cls) => { const e = new El("span"); e.className = cls; e._sel = sel; this.children.push(e); e.parentNode = this; return e; };
    if (v.includes("tg-kids")) mk(".tg-kids", "tg-kids");
    if (v.includes("seq-kids")) mk(".seq-kids", "seq-kids");
    if (v.includes("tglabel")) mk(".tglabel", "tglabel");
    if (v.includes("tgsum")) mk(".tgsum", "tgsum");
    if (v.includes("tgtok")) mk(".tgtok", "tgtok");
    if (v.includes("twork")) mk(".twork", "twork");
    if (v.includes("tally")) mk(".tally", "tally");
    if (v.includes("seqlabel")) mk(".seqlabel", "seqlabel");
    if (v.includes("tgroup-rw")) mk(".tgroup-rw", "tgroup-rw");
  }
  get innerHTML() { return this._html; }
  querySelector(sel) {
    const want = sel.replace(/^\./, "");
    const find = (el) => {
      for (const c of el.children) { if (c.classList.contains(want)) return c; const r = find(c); if (r) return r; }
      return null;
    };
    return find(this);
  }
  querySelectorAll(sel) { return []; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  closest(sel) { let e = this; while (e) { if (sel === "details.seqgroup" && e.classList.contains("seqgroup")) return e; e = e.parentNode; } return null; }
  contains(x) { let e = x; while (e) { if (e === this) return true; e = e.parentNode; } return false; }
  removeAttribute() {}
}
const _logEl = new El("div");
function $(id) { return id === "log" ? _logEl : null; }
let _turnGroup = null, _turnN = 0, _turnNBase = 0;
function _setTurnGroup(v) { _turnGroup = v; return v; }
function _setTurnN(v) { _turnN = v; return v; }
function _setTurnNBase(v) { _turnNBase = v; return v; }
function _turnHeadPing() {}
function _openSection() {}
function _takeSayWork() { return false; }
function _isSeqWork(el) { return !!(el._seqWork); }
function _shortTok(n) { return String(n); }
function _cmpStr(c) { return ""; }
function _turnKids() { return null; }
let _activeNodeId = null;
function _setActiveNodeId(v) { _activeNodeId = v; return v; }
function rewindTurnGroup() {}
function _updateTreeTools() {}
const document = { createElement: (t) => new El(t) };
const Node = { DOCUMENT_POSITION_FOLLOWING: 4 };
'''

DRIVER = r'''
function inside(el, anc) { let e = el; while (e) { if (e === anc) return true; e = e.parentNode; } return false; }
function row(label, seq) { const d = document.createElement("div"); d._label = label; if (seq) d._seqWork = true; return d; }
const out = {};
// C: the head's own rows land inside the head
const headKids = _headGroup("10k -> 2k tokens");
const head = _turnGroup;
out.headIsHead = !!head && head.classList.contains("head");
const summaryRow = row("summary");
if (headKids) headKids.appendChild(summaryRow);
const retainedRow = row("retained-answer");
_logAppend(retainedRow);
out.retainedInHead = inside(retainedRow, head);
const markerRow = row("compact-marker");
_logAppend(markerRow);
out.markerInHead = inside(markerRow, head);
// A: a steered user row after the head must NOT nest in the head
const steerRow = row("steer-user");
_turnGroupAppend(steerRow, {});
out.steerInHead = inside(steerRow, head);
out.steerAtRootOrTurn = !out.steerInHead;
// B: post-boundary rows after the marker close. An assistant row while the
// head is STILL active is the retained answer (JAG-486) and belongs inside;
// after _headGroupClose() (the compact marker in replay) nothing may nest.
_headGroup(""); const headB = _turnGroup;
_headGroupClose();
const aiRow = row("assistant-after");
_logAppend(aiRow);
out.aiInHead = inside(aiRow, headB);
const seqRow = row("seq-after", true);
_logAppend(seqRow);
out.seqInHead = inside(seqRow, headB);
// D: a normal turn group still collects its rows
_turnGroupClose();
const turnKids = _turnGroupNew({});
const turnRow = row("turn-row");
_turnGroupAppend(turnRow, {});
out.turnRowInTurn = inside(turnRow, _turnGroup) && !_turnGroup.classList.contains("head");
console.log(JSON.stringify(out));
'''

js = HARNESS + "\n" + "\n".join(EXTRACTED[n] for n in FUNCS if EXTRACTED[n]) + "\n" + DRIVER
node = shutil.which("node")
check("S1 node is available to drive the grouping functions", node is not None)
if node:
    tmp = tempfile.mkdtemp(prefix="headgroup-")
    try:
        path = os.path.join(tmp, "drive.js")
        with open(path, "w", encoding="utf-8") as f:
            f.write(js)
        r = subprocess.run([node, path], capture_output=True, text=True, timeout=60)
        out = {}
        for line in (r.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    import json
                    out = json.loads(line)
                except Exception:
                    pass
        if r.returncode != 0 or not out:
            check("S2 driver ran", False, (r.stderr or r.stdout)[:400])
        else:
            check("C0 the head group is created as a head", out.get("headIsHead") is True, out)
            check("C1 the retained answer lands INSIDE the head (JAG-486)",
                  out.get("retainedInHead") is True, out)
            check("C2 the compact marker lands INSIDE the head (JAG-486)",
                  out.get("markerInHead") is True, out)
            check("A1 a steered user row is NOT nested in the head",
                  out.get("steerInHead") is False, out)
            check("B1 an assistant row is NOT nested in the head",
                  out.get("aiInHead") is False, out)
            check("B2 a seq work row is NOT nested in the head",
                  out.get("seqInHead") is False, out)
            check("D1 a normal turn group still collects its rows",
                  out.get("turnRowInTurn") is True, out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
