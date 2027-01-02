#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract ((evolved 8a74f5953eca) — todo labels name a REAL owner (single source of truth).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""bb3c440cabf6 (evolved 8a74f5953eca) — todo labels name a REAL owner (single source of truth).

"A155.n40" was a phantom: the node is "n40", its session's agent is A49,
its session number is J155 — no A155 exists anywhere (41 agents, jobs
J12-J22). Labels must resolve against the roster, never fabricate:

- designated session -> the agent id (A49.n40);
- plain session    -> its own session number in the J namespace (J180.n87);
- the Plan header carries NO session/job number at all since 8a74f5953eca (a bare
  "J155" prefix read as a nonexistent team job; the run id identifies the
  run, the session lives in the sidebar per 0d040769599f).

Static, deterministic, no model/browser.
Run: python tests/acceptance/bb3c440cabf6_todo_owner_truth.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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

HTML = _read_spa(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


_todo = HTML.split("function _todoid")[1][:600]
# The Plan header is the module's `$("graphHead").innerHTML` assignment; anchor on
# it (13-plan-goal.js) so a second `graphHead` write cannot shift the window.
_segs = HTML.split('$("graphHead").innerHTML')
_head = _segs[1].split("taskCount")[0] if len(_segs) > 1 else ""

check("T1 the label owner resolves against the roster (designated agent)",
      "_agents[sessionId]" in _todo)
check("T2 the todo prefix is always a REAL agent id (EV-30: no session sequence)",
      # The phantom this pinned was an A id that no agent owned (A155 for a session
      # whose number was J155). Now every session IS an agent, so the prefix is its
      # own A<n> and the J sequence no longer exists — there is nothing to fabricate.
      '"J" + curJob' not in HTML and '"A" + curJob' in _todo)
check("T3 the Plan header carries no session/job number (8a74f5953eca)",
      # 2026-12-13: `const _jid` legitimately lives in the JOB-CARD module
      # (04-toolcards.js) for the tool-card identity — the pin's intent is the
      # PLAN HEADER (`_head`) showing the run id, not the whole SPA.
      "const _jid" not in _head and "session number" not in _head,
      "run id only; sidebar owns session identity")
check("T4 no regression (counts, dropdown, history, rewind, roster map)",
      "nodes \u00b7 " in _head and "goalfull" in _head
      and "OLD PLAN" in HTML and "rewind to just before this todo" in HTML
      and "_agents[a.session] = a" in HTML)

print("\n%d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
