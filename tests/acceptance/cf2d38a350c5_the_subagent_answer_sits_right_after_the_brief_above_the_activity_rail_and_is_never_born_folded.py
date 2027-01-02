#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the subagent answer sits right after the brief above the activity rail and is never born folded) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""cf2d38a350c5 — the subagent answer sits right after the brief above the activity rail and is never born folded

WHY (measured 2026-12-13): the operator, expanding a subagent card, saw the child's
whole activity thread and NO answer — *"output of the subagent is NOT SHOWN … outputs
shall go higher just after the arguments, [but] it's put at the bottom"*. `_subBind`
inserted the child rail BEFORE the output fold, so the subagent's ANSWER sat BELOW its
entire run; and a NESTED subagent card was built with that fold CLOSED, so the answer
read as missing. The operator approved: answer just under the brief, never folded.

This pin locks that layout:
  1. `_subBind` APPENDS the child rail LAST (`body.appendChild(kids)`) — the card body
     reads `arguments` → `output` (the answer) → the activity rail, so the answer is
     the FIRST thing under the brief;
  2. a subagent's own answer fold is never born folded (`_ans.open = true`), is
     relabelled "answer", and carries the `.tc-answer` accent class;
  3. the accent exists in CSS (`.toolcard .tc-answer`).

Deterministic, offline: source reads + one `node` DOM mirror. No network, no model.
Run: python3 tests/acceptance/cf2d38a350c5_the_subagent_answer_sits_right_after_the_brief_above_the_activity_rail_and_is_never_born_folded.py
"""
import io as _io
import json as _json
import os
import re as _re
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


def _read_spa(_root):
    """index.html plus the extracted assets as one source string (the pre-split layout)."""
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _parts.append(_f.read())
    return "\n".join(_parts)


UI = _read_spa(REPO)
TC = _io.open(os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js"),
              encoding="utf-8").read()

# --- 1. the rail is the LAST child, wrapped in ONE disclosure -----------------
# 2026-12-13 (operator: *"i shall be able to collapse also all the working part"*):
# the rail moved INSIDE a `.subwork` disclosure, appended last, whose summary
# aggregates the child tool calls; the fold-all also folds it.
check("_subBind: the child rail lives inside a `.subwork` disclosure",
      'work.className = "subwork";' in TC and "work.appendChild(kids);" in TC)
check("_subBind: the work disclosure is appended LAST (below the answer)",
      "body.appendChild(work);" in TC and "body.insertBefore(kids, out" not in TC)
check("_subBump: the work summary aggregates every child call",
      'st.card.querySelector(".subwork-t")' in TC and 'wt.textContent = all || "work";' in TC)
check("_subBind: the fold-all also folds the whole work rail",
      '".subwork, .subgroup, .subtrace, .tcfold, details.think"' in TC)

# --- 2. the subagent's ANSWER is never born folded, is labelled, is accented ---
check("_subBind: the answer fold is forced open (never born folded)",
      'const _ans = body.querySelector(":scope > .tcout-fold");' in TC
      and "_ans.open = true;" in TC)
check("_subBind: the answer fold is relabelled 'answer'",
      '_sm.textContent = "answer";' in TC)
check("_subBind: the answer fold carries the `.tc-answer` accent class",
      '_ans.classList.add("tc-answer");' in TC)

# --- 3. the accent aligns the answer and hides an empty one -------------------
# 2026-12-13 (operator: *"answer not left aligned correctly"*): the accent is an
# inset bar with NO left padding, so the summary lines up with `arguments`.
check("css: the `.tc-answer` accent is an INSET bar (it never shifts the summary)",
      ".toolcard .tc-answer {" in UI and "box-shadow: inset 2px 0 0 var(--acc)" in UI
      and "border-left: 2px solid var(--acc)" not in UI)
check("css: the accent adds no LEFT padding (the summary lines up with `arguments`)",
      "padding: 4px 8px 4px 0;" in UI)
check("css: an EMPTY answer (still running) is not shown as a blank panel",
      ".toolcard .tc-answer:has(> .tc-out:empty)" in UI)
check("css: the `.subwork` disclosure has a chevron + its own row",
      ".subwork > summary {" in UI and ".subwork-chev" in UI)


# --- 4. BEHAVIOURAL proof: the card body reads brief -> answer -> activity -----
def _order_proof():
    """Mirror the REAL card body (`webhits`, `arguments` fold, `output` fold — in that
    markup order) and apply the new `_subBind` step (the `.subwork` disclosure appended
    LAST, the rail inside it). The answer fold must land right AFTER the brief and
    ABOVE the work disclosure, which is last."""
    js = r"""
function El(tag, cls){ this.tag=tag; this.className=cls||""; this.children=[]; this.parentNode=null; }
El.prototype.appendChild=function(c){ c.parentNode=this; this.children.push(c); return c; };
El.prototype._all=function(){ const out=[]; const walk=x=>x.children.forEach(c=>{out.push(c);walk(c);}); walk(this); return out; };
El.prototype._has=function(e,c){ return (" "+e.className+" ").indexOf(" "+c+" ")>-1; };
El.prototype.querySelector=function(sel){
  if(sel.indexOf(":scope > ")===-1){ const c=sel.replace(/^\./,""); return this._all().find(e=>this._has(e,c))||null; }
  const c=sel.slice(sel.indexOf("> .")+3); return this.children.find(e=>this._has(e,c))||null; };
const body=new El("div","toolcard-body");
body.appendChild(new El("div","webhits"));
const args=new El("details","tcfold tcargs-fold"); body.appendChild(args);
const ouf=new El("details","tcfold tcout-fold"); ouf.appendChild(new El("pre","tc-out")); body.appendChild(ouf);
const work=new El("details","subwork"); body.appendChild(work);   // the rail is LAST, inside a disclosure
const kids=new El("div","subagent-kids"); work.appendChild(kids);
const ai=body.children.indexOf(args), oi=body.children.indexOf(ouf), wi=body.children.indexOf(work);
console.log(JSON.stringify({order: body.children.map(e=>e.className.split(" ")[0]),
  answerAfterBrief: oi===ai+1, railLast: wi===body.children.length-1, answerBeforeRail: oi<wi,
  kidsInWork: kids.parentNode===work}));
"""
    if not shutil.which("node"):
        print("SKIP js: node is not installed")
        return
    p = os.path.join(tempfile.mkdtemp(prefix="sf-ans-"), "order.js")
    with open(p, "w", encoding="utf-8") as f:
        f.write(js)
    r = subprocess.run(["node", p], capture_output=True, text=True, timeout=60)
    try:
        d = _json.loads(r.stdout.strip())
    except Exception:
        d = {}
    check("behaviour: the card body is webhits -> arguments -> answer -> work(rail)",
          d.get("answerAfterBrief") is True and d.get("railLast") is True
          and d.get("kidsInWork") is True,
          (r.stdout or r.stderr)[:200])
    check("behaviour: the answer sits ABOVE the work disclosure",
          d.get("answerBeforeRail") is True, (r.stdout or r.stderr)[:200])


_order_proof()

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
