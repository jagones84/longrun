#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (an empty agentcall.wait is TAUGHT its one-of payload, and the) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""038cef649d07 — an empty agentcall.wait is TAUGHT its one-of payload, and the
verifier verdict row is never a VOID fold.

WHY (operator screenshots, 2026-12-16):

1) `agentcall.wait` called with `input: "{}"` failed with the RAW gate rejection
   `exit=64 ... agentcall.wait needs exactly one of message_id (a reply) or job
   (a terminal state)` — measured twice in session `architect` (cards
   `args={}`). The empty-call teaching path exists precisely to turn a payload-less
   call into a retry naming the payload, but the contract of this tool is
   EITHER-OR: its schema declares `required: []` and NO `anyOf`, so
   `_empty_required('agentcall.wait')` is `()` and `_empty_call_note` is "".
   The provider therefore never learned the constraint either (a native call to a
   schema with no required field is valid by construction), so the model emits
   `{}` and the gate answers a raw error.

2) a `harness Verifier` row under a turn rendered as a `<details>` fold with an
   EMPTY `<pre>` body: the verdict was persisted as the boolean alone
   (`meta.goal_verdict`) before the detail sidecar existed (measured:
   sessions/ed002625fb17.json msg 1 -> meta = {"goal_verdict": "unverified"}),
   and `_goalVerdictRow` always builds the fold, filling the body only when
   detail is present. The operator opens it and finds nothing — a menu that
   opens onto a void.

Deterministic: real schemas + the real renderer executed in node (fake DOM).
Run: python3 tests/acceptance/038cef649d07_an_empty_agentcall_wait_is_taught_its_one_of_payload_and_the_verifier_verdict_row_is_never_a_void_fold.py
"""
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-empty-wait-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "RUNS_DIR", "EDITS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A            # noqa: E402
from longrun.tools import registry as R         # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- A: agentcall.wait DECLARES its either-or contract ---------------------
_schema = ((R.tool_spec("agentcall.wait") or {}).get("schema") or {})
_branches = [list((br or {}).get("required") or []) for br in (_schema.get("anyOf") or [])]
check("A1 the schema declares the either-or (anyOf) instead of an empty contract",
      sorted(sorted(x) for x in _branches) == [["job"], ["message_id"]], _branches)
check("A2 each branch names a DECLARED property (the schema is coherent)",
      bool(_schema.get("anyOf"))
      and all(set(br.get("required") or []) <= set((_schema.get("properties") or {}))
              for br in _schema.get("anyOf") or []),
      _schema.get("anyOf"))
_wire = {}
for _t in R.openai_tools(names=["agentcall.wait"]):
    _wire = _t.get("function", {}).get("parameters") or {}
check("A3 the wire schema carries anyOf (the model can SEE the requirement)",
      bool(_wire.get("anyOf")), _wire)
check("A4 a schema with anyOf still declares no plain `required`",
      not (_schema.get("required") or []), _schema.get("required"))


# ---- B: an EMPTY agentcall.wait is TAUGHT, not dispatched to a raw gate ----
_note = A._empty_call_note("agentcall.wait", {},
                           {"action": "tool", "tool": "agentcall.wait",
                            "args": {}, "_native": True}, native_offered=False)
check("B1 an empty agentcall.wait is taught (a note, not a dispatch)",
      bool(_note), _note)
check("B2 the note names BOTH alternatives",
      "message_id" in _note and "job" in _note, _note[:260])
check("B3 the note says the harness executed nothing",
      "NOTHING was executed" in _note, _note[:200])
check("B3b the copyable template is ONE clean envelope (nothing appended after it)",
      _tpl.strip().endswith("}}") and " or " not in _tpl and "," not in _tpl.split("args", 1)[-1]
      if (_tpl := A._empty_template("agentcall.wait")) else False, _tpl)
check("B3c with its placeholders filled the template PARSES (never broken JSON)",
      json.loads(re.sub(r"<[^>]*>", '"x"', _tpl)).get("tool") == "agentcall.wait", _tpl)
check("B3d the note names every branch (the template can only show one)",
      all(br in _note for br in ("message_id", "job")), _note)
check("B4 a call that carries one of them is untouched",
      A._empty_call_note("agentcall.wait", {"message_id": "abc"}, None) == ""
      and A._empty_call_note("agentcall.wait", {"job": "J1"}, None) == "")
check("B5 the either-or tools that already declare anyOf stay consistent",
      all(A._empty_call_note(t, {}, {"action": "tool", "tool": t, "args": {}})
          for t in ("skills.install", "session.delete", "ruleaudit.scan")),
      "an anyOf tool with an empty call must be taught its alternatives")


# ---- C: the verdict row NEVER renders a fold with an empty body ------------
node = shutil.which("node")
check("C0 node present for the renderer execution", bool(node))
if node:
    src = open(os.path.join(REPO, "webui", "assets", "app", "05-transcript.js"),
               encoding="utf-8").read()
    m = re.search(r"function _goalVerdictRow\(el, ok, detail\) \{.*?\n\}\n", src, re.S)
    check("C1 the renderer was extracted from the shipped file", bool(m))
    fn = m.group(0) if m else ""
    js = r"""
const document = {
  createElement(tag) {
    const node = {
      tag, className: "", innerHTML: "", hidden: false, open: false,
      children: [], parentNode: null,
      // 2026-12-29: the renderer now calls appendChild(itemCopyBtn(...)) on the
      // row — the fake node needs it or the isolated eval throws.
      appendChild(n) { this.children.push(n); return n; },
      querySelector(sel) {
        if (sel === ".vstate") return (this._vstate = this._vstate || {textContent: ""});
        if (sel === ".vbody") return (this._vbody = this._vbody || {textContent: "", hidden: true});
        // 2026-12-29: the renderer now also attaches a copy button to <summary>
        // (itemCopyBtn) — give the fake node a summary child with appendChild.
        if (sel === "summary") return (this._vsum = this._vsum || {appendChild() {}});
        return null;
      },
    };
    return node;
  },
};
// 2026-12-29: the renderer attaches a copy button (itemCopyBtn, defined in
// 05-transcript.js) to the verdict row — stub it for the isolated eval.
function itemCopyBtn() { return {tag: "button"}; }
function _mkEl() {
  const parent = {children: [], insertBefore(node, _ref) { this.children.push(node); node.parentNode = this; }};
  const el = {parentNode: parent, nextSibling: null, nextElementSibling: null};
  return el;
}
__FN__
const out = [];
const withDetail = _mkEl();
const r1 = _goalVerdictRow(withDetail, false, {objective: "o", how: "h", missing: ["m1"]});
out.push({case: "detail", tag: r1 && r1.tag, body: r1 && r1._vbody && r1._vbody.textContent});
const noDetail = _mkEl();
const r2 = _goalVerdictRow(noDetail, false, null);
out.push({case: "nodetail", tag: r2 && r2.tag,
          body: (r2 && r2._vbody && r2._vbody.textContent) || "",
          state: (r2 && r2._vstate && r2._vstate.textContent) || ""});
const verifiedNoDetail = _mkEl();
const r3 = _goalVerdictRow(verifiedNoDetail, true, null);
out.push({case: "verified_nodetail", tag: r3 && r3.tag,
          body: (r3 && r3._vbody && r3._vbody.textContent) || "",
          state: (r3 && r3._vstate && r3._vstate.textContent) || ""});
console.log(JSON.stringify(out));
"""
    jsp = os.path.join(TMP, "verdictrow.js")
    with open(jsp, "w", encoding="utf-8") as fh:
        fh.write(js.replace("__FN__", fn))
    try:
        p = subprocess.run([node, jsp], capture_output=True, text=True, timeout=60)
        rows = json.loads(p.stdout.strip() or "[]") if p.returncode == 0 else []
    except Exception as e:  # noqa: BLE001
        rows = []
        print("node run failed:", e, p.stderr[:300] if "p" in dir() else "")
    by = {r["case"]: r for r in rows}
    check("C2 a row WITH detail is the expandable fold (regression guard)",
          by.get("detail", {}).get("tag") == "details"
          and "missing:" in (by.get("detail", {}).get("body") or ""), by.get("detail"))
    check("C3 a row with NO detail is NOT a fold (no menu that opens onto a void)",
          by.get("nodetail", {}).get("tag") != "details", by.get("nodetail"))
    check("C4 it still states the verdict",
          "NOT verified" in (by.get("nodetail", {}).get("state") or ""), by.get("nodetail"))
    check("C5 the verified/no-detail row is not a void fold either",
          by.get("verified_nodetail", {}).get("tag") != "details"
          and "verified" in (by.get("verified_nodetail", {}).get("state") or ""),
          by.get("verified_nodetail"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
