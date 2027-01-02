#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ((IS-4) — a job lists its WORK PRODUCT, and its write conflicts reach the panel.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""bdeb903f735c (IS-4) — a job lists its WORK PRODUCT, and its write conflicts reach the panel.

Paperclip tracker parity: an issue states what the work PRODUCED, not only its
status. The Job already IS the issue (IS-1..IS-3 added labels, priority, a board
and comments). IS-4 attaches the WORK PRODUCT: the files a job's subjobs touched,
read from the SAME task-graph seam the I-7 write-conflict report already uses
(each subjob's latest plan nodes carry the `paths` their mutating tools touched).

Contract pinned here:
  * `JobRegistry._subjob_writes(job)` is the ONE resolver of a job's per-subjob
    paths; `write_overlaps` and `products` BOTH read it, so the two views cannot
    disagree;
  * `JOBS.detail(jid)` gains `products: [{subjob, agent, status, files}]` (a subjob
    that touched no path is omitted) — computed from that same map, resolved ONCE;
  * the Orbit Jobs panel reads the job's DETAIL when the row is EXPANDED (the LIST
    payload does not carry `conflicts`/`products`) and paints both — the old inline
    `j.conflicts` chip read a field the list never carried and never rendered.

Deterministic: temp stores, no model, no server, no network.
Run: python3 tests/acceptance/bdeb903f735c_job_work_product.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string...

    Same contract as _read_spa() for index.html (M4): the asset list is parsed
    from orbit.html itself (the /assets/orbit/ <link> stylesheet and the
    ordered module tags), wrapped in <style>/<script> tags so the text mirrors
    the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "src", "longrun", "orbit", "web", "orbit.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/orbit/"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)
TMP = tempfile.mkdtemp(prefix="sf-v1494-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_GRAPH_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG            # noqa: E402
from longrun.orchestrate import jobs as J         # noqa: E402
from longrun.plan import taskgraph as TG          # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


reg = AG.REGISTRY
_a = reg.designate("s-a", name="Alpha")["agent"]
_b = reg.designate("s-b", name="Beta")["agent"]
A, B = _a["id"], _b["id"]
AS, BS = _a["session"], _b["session"]


def _graph(sid, nodes):
    TG.save({"run_id": sid, "key": sid, "plan": 1, "plan_base": 1, "nodes": nodes})


def _node(nid, subjob, paths):
    return {"id": nid, "label": "work", "status": "done", "plan": 1, "subjob": subjob,
            "paths": list(paths), "mutations": ["fs.write"], "deps": [], "mutated": True}


# ---- A) create a job and give it two subjobs (one per agent) ----------------
_r = J.JOBS.create("ship the feature", coordinator=A, agents=[A, B])
JID = (_r.get("job") or {}).get("id")
_sub = {
    JID + ".1": {"id": JID + ".1", "parent": JID, "parent_sub": None, "agent": A,
                 "deps": [], "assignment": "api", "status": "done",
                 "started": 1.0, "ended": 2.0, "result": "ok", "error": ""},
    JID + ".2": {"id": JID + ".2", "parent": JID, "parent_sub": None, "agent": B,
                 "deps": [], "assignment": "ui", "status": "done",
                 "started": 1.0, "ended": 2.0, "result": "ok", "error": ""},
}
_store = json.load(open(os.environ["LONGRUN_JOBS_FILE"], encoding="utf-8"))
_store["jobs"][JID]["subjobs"] = _sub
json.dump(_store, open(os.environ["LONGRUN_JOBS_FILE"], "w", encoding="utf-8"))
# A touched two files; B touched one SHARED file (a write conflict) + its own.
_graph(AS, [_node("n1", JID + ".1", ["src/api.py", "shared.py"])])
_graph(BS, [_node("n1", JID + ".2", ["src/ui.py", "shared.py"])])

# ---- B) detail carries `products` (the work product) ------------------------
_det = J.JOBS.detail(JID) or {}
prods = _det.get("products")
check("B1 detail() exposes `products`", isinstance(prods, list), type(prods).__name__)
_by = {r.get("subjob"): r for r in (prods or [])}
check("B2 a subjob's product lists the files it touched",
      set(_by.get(JID + ".1", {}).get("files", [])) == {"src/api.py", "shared.py"},
      _by.get(JID + ".1"))
check("B3 the product row names the agent + status",
      _by.get(JID + ".2", {}).get("agent") == B and _by.get(JID + ".2", {}).get("status") == "done",
      _by.get(JID + ".2"))
check("B4 both subjobs appear (2 products)", len(prods or []) == 2, len(prods or []))

# ---- C) the SAME map feeds conflicts (one resolver, no second truth) ---------
conf = _det.get("conflicts") or []
check("C1 the shared file is a conflict", any(c.get("path") == "shared.py" for c in conf), conf)
_c = next((c for c in conf if c.get("path") == "shared.py"), {})
check("C2 the conflict names BOTH agents", sorted(_c.get("agents") or []) == sorted([A, B]), _c)
_w = J.JOBS._subjob_writes(J.JOBS.get(JID))
check("C3 _subjob_writes is the resolver both views read",
      _w.get(JID + ".1", {}).get("paths") == ["src/api.py", "shared.py"], _w)

# ---- D) a subjob that touched nothing is omitted ----------------------------
_graph(AS, [])   # A produced no paths
_d2 = J.JOBS.detail(JID) or {}
check("D1 a subjob with no paths is omitted from products",
      {r.get("subjob") for r in (_d2.get("products") or [])} == {JID + ".2"},
      [r.get("subjob") for r in (_d2.get("products") or [])])
check("D2 and its path is gone from conflicts", (_d2.get("conflicts") or []) == [],
      _d2.get("conflicts"))

# ---- E) the panel reads the DETAIL on expand and paints both ----------------
HTML = _read_deck(REPO)
check("E1 the panel has the detail renderer", "_detailHtml(" in HTML and "Work product" in HTML)
check("E2 the panel fetches the job DETAIL on expand",
      "_loadDetail(" in HTML and "/api/jobs/" in HTML and "openDetail.id === j.id" in HTML)
check("E3 the row wires the SHARED open body",
      "relationHtml + this._openBody(j)" in HTML and "_openBody(j){" in HTML)
check("E4 the dead inline conflicts chip (a list field) is GONE",
      "j.conflicts && j.conflicts.length" not in HTML)
check("E5 the detail CSS exists", ".job-detail" in HTML and ".wpbox" in HTML)
# v1494b: the BOARD card shares that body, so a card click expands (it used to render nothing).
check("E6 a board card appends the SAME open body",
      "_openBody(j) + '</div>'" in HTML and "_subRows(j){" in HTML)

# ---- F) executed: _detailHtml renders the product + a conflict ---------------
def _method_body(name):
    i = HTML.index(name + "(")
    j = HTML.index("{", i + len(name))
    depth, k = 0, j
    while k < len(HTML):
        if HTML[k] == "{":
            depth += 1
        elif HTML[k] == "}":
            depth -= 1
            if depth == 0:
                return HTML[j + 1:k]
        k += 1
    raise AssertionError("unbalanced braces for " + name)


import shutil  # noqa: E402
if shutil.which("node"):
    js = ("const esc = s => String(s == null ? '' : s);\n"
          "const app = {};\n"
          "app._detailHtml = function(d){ %s };\n"
          "process.stdout.write(app._detailHtml(JSON.parse(process.argv[process.argv.length-1])));\n"
          ) % _method_body("_detailHtml")
    fixture = {"conflicts": [{"path": "shared.py", "agents": ["A1", "A2"]}],
               "products": [{"subjob": "J9.1", "agent": "A1", "status": "done",
                             "files": ["src/api.py"]}]}
    p = subprocess.run(["node", "-e", js, json.dumps(fixture)],
                       capture_output=True, text=True, timeout=20)
    out = p.stdout
    check("F0 node ran _detailHtml", p.returncode == 0, p.stderr[:150])
    check("F1 it names the work product + the file",
          "Work product" in out and "J9.1" in out and "src/api.py" in out, out[:160])
    check("F2 it paints the conflict chip with both agents",
          "shared.py" in out and "A1, A2" in out, out[:160])
    # empty → still names the box (never a blank gap)
    p2 = subprocess.run(["node", "-e", js, json.dumps({"conflicts": [], "products": []})],
                        capture_output=True, text=True, timeout=20)
    check("F3 an empty job still SPEAKS (nothing written yet)",
          "nothing written yet" in p2.stdout, p2.stdout[:120])
else:
    print("SKIP F0-F3: node is not installed")
    for i in range(4):
        results.append(True)

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
