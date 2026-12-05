#!/usr/bin/env python3
"""v604 (evolved v607) — todo labels name a REAL owner (single source of truth).

"A155.n40" was a phantom: the node is "n40", its session's agent is A49,
its session number is J155 — no A155 exists anywhere (41 agents, jobs
J12-J22). Labels must resolve against the roster, never fabricate:

- designated session -> the agent id (A49.n40);
- plain session    -> its own session number in the J namespace (J180.n87);
- the Plan header carries NO session/job number at all since v607 (a bare
  "J155" prefix read as a nonexistent team job; the run id identifies the
  run, the session lives in the sidebar per v606).

Static, deterministic, no model/browser.
Run: python tests/acceptance/v604_todo_owner_truth.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string.
    2026-12-06: the SPA's inline <style>/<script> moved to webui/assets/;
    the wrapping tags keep the pre-split textual shape for parsers and
    grep anchors alike."""
    import io as _io
    _parts = []
    for _rel, _wrap in (("webui/index.html", None),
                        ("webui/assets/app.css", "style"),
                        ("webui/assets/app.js", "script")):
        _p = os.path.join(_root, _rel)
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap) if _wrap else _c)
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


_todo = HTML.split("function _todoid")[1][:600]
_segs = HTML.split('graphHead")')
_head = _segs[2].split("taskCount")[0] if len(_segs) > 2 else ""

check("T1 the label owner resolves against the roster (designated agent)",
      "_agents[sessionId]" in _todo)
check("T2 the todo prefix is always a REAL agent id (EV-30: no session sequence)",
      # The phantom this pinned was an A id that no agent owned (A155 for a session
      # whose number was J155). Now every session IS an agent, so the prefix is its
      # own A<n> and the J sequence no longer exists — there is nothing to fabricate.
      '"J" + curJob' not in HTML and '"A" + curJob' in _todo)
check("T3 the Plan header carries no session/job number (v607)",
      "const _jid" not in HTML and "session number" not in _head,
      "run id only; sidebar owns session identity")
check("T4 no regression (counts, dropdown, history, rewind, roster map)",
      "nodes \u00b7 " in _head and "goalfull" in _head
      and "OLD PLAN" in HTML and "rewind to just before this todo" in HTML
      and "_agents[a.session] = a" in HTML)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
