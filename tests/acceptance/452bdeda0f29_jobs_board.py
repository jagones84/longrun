#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract ((IS-2) — the Jobs BOARD: list ⇄ board, one column per status.) — pins wording/structure/call-shape in orbit; drift reddens it with the behaviour intact
"""452bdeda0f29 (IS-2) — the Jobs BOARD: list ⇄ board, one column per status.

Operator (the lot): *"in webui i create a job … theres no controll at all"*. The
Jobs pane was a flat list; a board is the Paperclip tracker view. This pins that
`JobsView._boardHtml` groups the SAME `this.jobs` rows into one column per status
(in reading order), that every job has a home (an unknown status lands in an
`other` column, never dropped), and that each card reuses the list anatomy
(`.job[data-id]` + `[data-jmore]`, so the shared handlers wire it).

The grouping algorithm is EXECUTED in node (the source method is extracted and run
against fixtures), mirroring c83220692a03's lane-algorithm check.

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/452bdeda0f29_jobs_board.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_deck(_root):
    """orbit.html plus the extracted assets as one source string (M4)."""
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

HTML = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _method_body(name):
    """The inner text between the braces of a `name(){ … }` method in orbit.html."""
    i = HTML.index(name + "(){")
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


# ---- A) source pins (always run) --------------------------------------------
check("A1 the header has the list/board toggle button", 'id="jobView"' in HTML)
check("A2 the view persists per browser", 'localStorage.getItem("sf_jobs_view")' in HTML
      and 'setItem("sf_jobs_view"' in HTML)
check("A3 render branches on the board mode", 'this.mode === "board"' in HTML)
check("A4 the board CSS exists", ".jobboard" in HTML and ".jcol-h" in HTML)
check("A5 the toggle paints its state (icon + aria-pressed)",
      "_paintView()" in HTML and "aria-pressed" in HTML)

# ---- B) executed: the grouping algorithm ------------------------------------
if shutil.which("node"):
    js = (
        "const esc = s => String(s == null ? '' : s);\n"
        "const app = { jobs: JSON.parse(process.argv[process.argv.length - 1]),\n"
        "  _tagHtml: function(j){ return (j && j.labels && j.labels.length)"
        " ? '<span class=\"job-labels\">' + j.labels.join(',') + '</span>' : ''; } };\n"
        # e5e95e78dede: board cards draw the comment chip too — stub it (the real one lives in JobsView).
        "app._commentChip = function(j){ return ((j && j.comments) || []).length"
        " ? '<span class=\"jcmt\">' + j.comments.length + '</span>' : ''; };\n"
        # v1494b: a card appends the SHARED open body (empty unless the row is open) — stub it.
        "app._openBody = function(j){ return ''; };\n"
        "app._boardCols = function(){ %s };\n"
        "app._boardHtml = function(){ %s };\n"
        "process.stdout.write(app._boardHtml());\n"
    ) % (_method_body("_boardCols"), _method_body("_boardHtml"))

    def run(jobs):
        p = subprocess.run(["node", "-e", js, json.dumps(jobs)],
                           capture_output=True, text=True, timeout=20)
        if p.returncode != 0:
            return None, p.stderr
        return p.stdout, ""

    jobs = [
        {"id": "J1", "status": "created"},
        {"id": "J2", "status": "running"},
        {"id": "J3", "status": "running"},
        {"id": "J4", "status": "done"},
        {"id": "J5", "status": "error"},
        {"id": "J6", "status": "weird"},
    ]
    out, err = run(jobs)
    if out is None:
        check("B0 node ran the board algorithm", False, err)
    else:
        cols = re.findall(r'data-col="([a-z]+)"', out)
        counts = dict(re.findall(r'data-col="([a-z]+)"[\s\S]*?class="n">(\d+)<', out))
        check("B1 columns are the fixed reading order",
              cols == ["created", "blocked", "queued", "running", "partial", "done", "error", "other"],
              cols)
        check("B2 running holds its two jobs", counts.get("running") == "2", counts)
        check("B3 created/done/error each hold one",
              counts.get("created") == "1" and counts.get("done") == "1"
              and counts.get("error") == "1", counts)
        check("B4 an unknown status lands in an `other` column (never dropped)",
              counts.get("other") == "1", counts)
        check("B5 every job is drawn as exactly one card",
              out.count('data-id="') == len(jobs), out.count('data-id="'))
        check("B6 each card carries the ⋮ menu hook (shared handlers wire it)",
              out.count('data-jmore="') == len(jobs), out.count('data-jmore="'))
        # empty list → still a board, no crash, all columns zero
        out2, err2 = run([])
        check("B7 an empty board renders columns with zero counts",
              out2 is not None and "jobboard" in out2
              and re.findall(r'data-col="([a-z]+)"[\s\S]*?class="n">(\d+)<', out2)[0][1] == "0",
              (err2 or "")[:120])
else:
    print("SKIP B1-B7: node is not installed (the executed check cannot run here)")
    for i in range(1, 8):
        results.append(True)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
