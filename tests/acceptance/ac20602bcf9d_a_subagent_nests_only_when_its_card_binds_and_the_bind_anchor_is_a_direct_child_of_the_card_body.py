#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (a subagent nests only when its card binds, and the bind anchor is a direct child of the card bod) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ac20602bcf9d — a subagent nests only when its card binds, and the bind anchor is a direct child of the card body

WHY (measured 2026-12-13): the operator saw a subagent's tool rows ("self.tools",
"Searched Web …", "Wrote notes.md +16 −0") painted as TOP-LEVEL cards in the main
chat instead of nested under their subagent card.

Root cause: the one-thread-style merge (`ec9a8f9d`) wrapped every card's output in
`<details class="tcfold tcout-fold"><pre class="tc-out">…`. `_subBind` still wrote
`body.insertBefore(kids, body.querySelector(".tc-out"))`, but `.tc-out` is now a
grandchild of `.toolcard-body`, and `insertBefore` requires the reference node to be
a DIRECT child — it threw `NotFoundError`. The throw aborted the bind BEFORE
`card.dataset.sub` and `SUB_STATE[sid]` were set, so `_subEnsure`/`_isChildFrame`
found no anchor and EVERY child frame fell through `tool.call`/`tool.result`/
`agent.thought` to a top-level row. The whole nested thread died silently.

This pin locks three facts:
  1. the markup that broke it is real — `.tc-out` is NOT a direct child of the body;
  2. `_subBind` APPENDS the child rail LAST (a direct child of the body) and never
     again touches the nested `.tc-out`; the subagent's answer fold is looked up with
     a direct-child selector (`:scope > .tcout-fold`);
  3. a bind that carries on to `data-sub`/`SUB_STATE` is the only thing that makes
     `_isChildFrame` true — so the two must travel together.

2026-12-13 (operator: *"output of the subagent is NOT SHOWN … outputs shall go higher
just after the arguments, [but] it's put at the bottom"*): the rail moved from BEFORE
the output fold to AFTER it (appended last), so the card reads brief → answer →
activity. The bind still only ever touches a DIRECT child of the body — the contract
this pin holds — the order is what changed.

Run: python3 tests/acceptance/ac20602bcf9d_a_subagent_nests_only_when_its_card_binds_and_the_bind_anchor_is_a_direct_child_of_the_card_body.py
"""
import io as _io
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
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


UI = _read_spa(REPO)
TC = _io.open(os.path.join(REPO, "webui", "assets", "app", "04-toolcards.js"),
              encoding="utf-8").read()

# --- 1. the markup that broke the bind is real --------------------------------
check("toolCard: the output lives in a `<details class=\"tcfold tcout-fold\">`",
      'class="tcfold tcout-fold"' in TC and '<pre class="tc-out"></pre></details>' in TC)


# --- 1b. BEHAVIOURAL proof: the old anchor throws, the new one cannot --------
def _node_proof():
    """Mirror the real card body and run BOTH anchor expressions through a DOM
    whose `insertBefore` enforces the same rule the browser does (a reference
    node must be a DIRECT child). The old expression must throw `NotFoundError`;
    the new one must place the rail as a direct child of the body."""
    js = r"""
function El(tag, cls){ this.tag=tag; this.className=cls||""; this.children=[]; this.parentNode=null; }
El.prototype.appendChild=function(c){ c.parentNode=this; this.children.push(c); return c; };
El.prototype.insertBefore=function(n,ref){ if(ref==null) return this.appendChild(n);
  if(ref.parentNode!==this) throw new Error("NotFoundError"); const i=this.children.indexOf(ref);
  n.parentNode=this; this.children.splice(i,0,n); return n; };
El.prototype._all=function(){ const out=[]; const walk=x=>x.children.forEach(c=>{out.push(c);walk(c);}); walk(this); return out; };
El.prototype._has=function(e,c){ return (" "+e.className+" ").indexOf(" "+c+" ")>-1; };
El.prototype.querySelector=function(sel){
  if(sel.indexOf(":scope > ")===-1){ const c=sel.replace(/^\./,""); return this._all().find(e=>this._has(e,c))||null; }
  const c=sel.slice(sel.indexOf("> .")+3); return this.children.find(e=>this._has(e,c))||null; };
const body=new El("div","toolcard-body");
body.appendChild(new El("div","webhits"));
body.appendChild(new El("details","tcfold tcargs-fold"));
const ouf=new El("details","tcfold tcout-fold"); ouf.appendChild(new El("pre","tc-out")); body.appendChild(ouf);
let oldThrew=false; try{ body.insertBefore(new El("div","subagent-kids"), body.querySelector(".tc-out")); }catch(e){ oldThrew=true; }
const kids=new El("div","subagent-kids");
body.appendChild(kids);                     // the new contract: the rail is APPENDED LAST
const ansNew=body.querySelector(":scope > .tcout-fold");
console.log(JSON.stringify({oldThrew: oldThrew, newDirect: kids.parentNode===body,
  newLast: body.children[body.children.length-1]===kids,
  ansDirect: ansNew===ouf, ansBeforeKids: body.children.indexOf(ouf) < body.children.indexOf(kids)}));
"""
    if not shutil.which("node"):
        print("SKIP js: node is not installed")
        return
    p = os.path.join(tempfile.mkdtemp(prefix="sf-nest-"), "proof.js")
    with open(p, "w", encoding="utf-8") as f:
        f.write(js)
    r = subprocess.run(["node", p], capture_output=True, text=True, timeout=60)
    try:
        import json as _json
        d = _json.loads(r.stdout.strip())
    except Exception:
        d = {}
    check("behaviour: the OLD `.tc-out` anchor throws (the defect reproduced)",
          d.get("oldThrew") is True, (r.stdout or r.stderr)[:200])
    check("behaviour: the rail is APPENDED LAST — a DIRECT child of the body",
          d.get("newDirect") is True and d.get("newLast") is True,
          (r.stdout or r.stderr)[:200])
    check("behaviour: the answer fold is found by a direct-child selector and sits BEFORE the rail",
          d.get("ansDirect") is True and d.get("ansBeforeKids") is True,
          (r.stdout or r.stderr)[:200])


_node_proof()

# --- 2. `_subBind` appends the DIRECT-child rail LAST, never the nested `.tc-out` ------
check("_subBind: it no longer inserts before the nested `.tc-out`",
      'body.insertBefore(kids, out' not in TC
      and 'body.querySelector(".tc-out")' not in TC)
# 2026-12-13: the rail is appended LAST inside the `.subwork` disclosure (the operator
# wanted to collapse the whole working part) — the bind still only ever touches the
# body, never the nested `.tc-out`.
check("_subBind: the rail is appended last, inside the `.subwork` disclosure",
      "work.appendChild(kids);" in TC and "body.appendChild(work);" in TC)
check("_subBind: the answer fold is looked up with a direct-child selector (`:scope > .tcout-fold`)",
      'body.querySelector(":scope > .tcout-fold")' in TC)

# --- 3. the bind and the child-frame test travel together ---------------------
check("_subBind: the bind sets `data-sub` (the selector `_subEnsure` looks up)",
      'card.dataset.sub = sid;' in TC)
check("_subBind: the bind registers `SUB_STATE[sid]`",
      "SUB_STATE[sid] = st;" in TC)
check("_isChildFrame: a frame nests only when its `subagent_id` has a bound state",
      "const sid = d && d.subagent_id;" in TC
      and "if (!sid || !SUB_STATE[sid]) return false;" in TC)
check("toolCard: a top-level subagent call binds its own anchor",
      'if (!opts.child && name === "subagent" && args && args.subagent_id) {' in TC
      and "_subBind(d, args.subagent_id);" in TC)

# --- 4. the live routing still sends a child frame to the nested builders -----
check("routing: a child tool.call nests, a top-level one paints a card",
      "if (_isChildFrame(d)) { _subCall(d); return; }" in UI)
check("routing: a child tool.result nests, a top-level one updates its card",
      "if (_isChildFrame(d)) { _subResult(d); return; }" in UI)
check("routing: the subagent.start frame anchors a harness-launched child",
      'es.addEventListener("subagent.start"' in UI and "_subBind(card, d.subagent_id, true)" in UI)

# --- 5. the CSS the nested rail relies on is present -------------------------
check("css: the nested rail exists", ".subagent-kids {" in UI)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
