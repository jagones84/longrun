#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (job↔todo coherence (JAG-299): scope an agent's task graph to the job.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""ec34604a7c78 — job↔todo coherence (JAG-299): scope an agent's task graph to the job.

Fixes the confusion where J2's still-open todos leaked into J3's run on the same
agent, producing a HUMAN-IN-THE-LOOP pivot (the model then reasoned about a task
list it was told not to touch). Locked here:
  * a job dispatch starts a FRESH plan on the agent's graph and tags it with the job id;
  * every node created under a job carries that `jid`;
  * the job messages no longer contradict the harness ("do NOT create or update a
    task list" fought AUTONOMOUS GOAL MODE's "FIRST emit write_todos");
  * the UI shows the job tag (constellation cluster header + main-app todo).

Deterministic, no live model. Run: python3 tests/ec34604a7c78_job_todos.py
"""
import os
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

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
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


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.join(REPO, "src"))

# 2026-11-01: this test used the REAL graph store, so it was only green on a virgin
# machine. `_scope_graph` bumps the plan ONCE per job id, so on the second run the
# graph still carried jid=J2 from the run before: the call was a no-op and the three
# scoping checks went red ("plan did not move"). The pins were right, the isolation
# was missing — every acceptance test owns its temp dirs (same block as acaf33addbb5).
TMP = tempfile.mkdtemp(prefix="sf-v296-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.plan import taskgraph as tg  # noqa: E402
from longrun.orchestrate import jobs as jobs_mod  # noqa: E402

SID = "v296scope"
g = tg.ensure(SID, session_id=SID, goal="unscoped")
n0 = tg.add_node(g, "step created with no active job")
check("a node built with no scoped job has no jid", n0.get("jid") is None)

# a job dispatch scopes the graph: fresh plan + job tag
jobs_mod.JOBS._scope_graph(SID, "J2", "goal of J2")
g = tg.load(SID)
check("scoping sets the graph's job id", g.get("jid") == "J2")
check("scoping bumps the plan", g.get("plan") == 2)
n1 = tg.add_node(g, "step for J2")
check("a node inherits the job id", n1.get("jid") == "J2")

# the same job (e.g. the coordinator's second turn) must NOT open another plan
jobs_mod.JOBS._scope_graph(SID, "J2", "goal of J2")
check("the same job does not bump the plan again", tg.load(SID).get("plan") == 2)

# a DIFFERENT job starts a fresh plan and moves the tag
jobs_mod.JOBS._scope_graph(SID, "J3", "goal of J3")
g = tg.load(SID)
check("a new job starts a fresh plan", g.get("plan") == 3 and g.get("jid") == "J3")
g = tg.load(SID)
check("the previous job's nodes are NOT on the current plan",
      all((n.get("plan", 1) != 3) for n in g["nodes"] if n.get("jid") == "J2"))
n2 = tg.add_node(g, "step for J3")
check("a node created under the new job carries the new jid", n2.get("jid") == "J3")
check("render_todos only lists the current plan",
      "step for J3" in tg.render_todos(tg.load(SID)) and "step for J2" not in tg.render_todos(tg.load(SID)))

# JAG-301: even when the job's plan still has an OPEN node, a manual turn must not
# inherit the job tag (the worker clears it — mimicked here at the graph level).
jobs_mod.JOBS._scope_graph(SID, "J4", "goal of J4")
g = tg.load(SID)
n_open = tg.add_node(g, "still-open job step")
check("an open job step still carries the job tag", n_open.get("jid") == "J4")
g = tg.load(SID)
g["jid"] = None                     # what a manual turn's worker does
tg.save(g)
n_manual = tg.add_node(tg.load(SID), "manual step on the same session")
check("a manual step does NOT inherit the job tag", n_manual.get("jid") is None,
      "got %r" % n_manual.get("jid"))

# ------------------------------------------------------------------ source locks
j = read("src", "longrun", "orchestrate/jobs.py")
check("_run_agent takes a jid", "def _run_agent(self, sid, message, model=None, jid=None," in j)
check("dispatch scopes the graph to the job", "self._scope_graph(sid, jid, message)" in j)
check("job messages no longer forbid a task list", "do NOT create or update a task list" not in j)
check("every job turn passes jid", j.count("jid=jid") >= 3)

t = read("src", "longrun", "plan/taskgraph.py")
check("add_node tags the node with the graph jid", '"jid": graph.get("jid")' in t)

# JAG-301: the job tag is per-TURN — a manual turn must clear it, else a finished
# job's tag lingered and mislabelled later todos (the same J2/J3 confusion).
s = read("src", "longrun", "core/server.py") + read("src", "longrun", "core/httpapi.py")
check("chat_stream_gen takes a per-turn jid",
      "def chat_stream_gen(sess, message, model, mark=None, autonomous=False, jid=None," in s)
check("the turn writes its jid onto the graph", '_existing["jid"] = jid' in s)
check("the non-stream chat path clears the job tag", '_ex["jid"] = None' in s)
check("a job passes its jid into the turn", "autonomous=True, jid=jid" in j)

o = _read_deck(REPO)
check("constellation header shows the job tag", "jtag" in o and "n.jid" in o)

gi = _read_spa(REPO)
check("main app renders the job tag on a todo", "_nodeJob" in gi and "n.jid" in gi)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)

