#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Orbit job rows: subjobs are INDENTED by depth and open their agent (JAG-335/JAG-484).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""cb9b87850e67 — Orbit job rows: subjobs are INDENTED by depth and open their agent (JAG-335/JAG-484).

The job panel listed the subjobs AND a flat per-agent `runs` list ("A8 done, A9 done,
A11 running") — the run rows are redundant: only the `JN.j` indexes carry the structure.
Each subjob row is now indented by its org depth and carries an explicit "↗ session"
button that opens the receiving agent's chat (JAG-484: the row itself is NOT a second
click-to-open — that would duplicate the ORG chart).

Deterministic, source-locked. Run: python3 tests/acceptance/cb9b87850e67_job_rows.py
"""
import os
import sys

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
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


o = _read_deck(REPO)

check("A1 subjob rows carry data-sub; a dedicated button carries data-go",
      'class="runrow subjob" data-sub="' in o and 'data-go="' in o)
check("A2 the row is NOT a click-to-open; the \u2197 session button reuses onOpenAgent",
      'querySelectorAll("[data-sub]")' in o and "el.onclick = (e) => e.stopPropagation()" in o
      and "this.onOpenAgent(el.dataset.agent)" not in o
      and 'querySelectorAll("[data-go]")' in o and "this.onOpenAgent(b.dataset.go)" in o)
check("A3 rows are INDENTED by the org depth", "depth * 16" in o and "padding-left:'" in o)
check("A4 depth comes from the id dots (J8.1 -> 0, J8.1.2 -> 1)",
      'String(sid).split(".").length - 2' in o)
check("A5 the redundant flat `runs` list is GONE",
      "Object.keys(runs)" not in o and "const runs = j.runs" not in o)
check("A6 the collapsed body is just the subjob rows",
      'const open = this.open === key;' in o
      and 'const subHtml = open ? subs.map(' in o
      and "subHtml + '</div>';" in o)
check("A7 coordinator and dependency relations render on a separate row",
      'class="job-item"' in o and 'class="job-meta"' in o
      and "j.blocked_by" in o)
check("A8 run and delete are ONE vertical menu per job (b393ef4ac309; 2decf525fbe8: the ONE gather menu)",
      'data-jmore="' in o and 'aria-label="job actions for ' in o
      and 'openJobMenu(ev, jid, canRun){' in o
      and 'run job' in o and 'delete job' in o
      and '>▶ run</button>' not in o)
check("A9 subjob session action is an icon with an explanation",
      'data-go="' in o and 'aria-label="Open ' in o
      and '\\u2197</button>' in o)
check("A10 the job goal can clamp to two readable lines",
      'class="muted job-goal"' in o and ".job-goal{" in o
      and "-webkit-line-clamp:2" in o and "white-space:normal" in o)

print("---")
ok = sum(1 for r in results if r)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
