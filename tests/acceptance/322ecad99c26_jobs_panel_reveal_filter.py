#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Orbit Jobs panel: a created job is REVEALED, and the pane has a filter.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""322ecad99c26 — the Orbit Jobs panel: a created job is REVEALED, and the pane has a filter.

Operator (2026-12-02): *"job dispatch from panel doesnt work no job appears when
clicking +job ! also theres no way to filter jobs in the pane… theres no controll
at all."* Reproduced headless (CDP): in a SESSION-scoped panel the list is filtered
to the session's agent, so a job given to ANOTHER agent was created (`J66`,
agents=["A2"]) and then vanished on the next paint — 7 rows before and after.

This pins the fix in `orbit.html`:
  A) after a successful create, a job OUT of the current filter WIDENS the scope
     (`setScope("all")`) and the create is NAMED (`toast("created " + id)`) — it can
     no longer be a silent no-op; `_inScope` keeps its meaning;
  B) the Jobs header carries a live text FILTER (`#jobFilter`, named), the view
     wires it, `render` applies `_matchFilter`, and the empty state offers the way
     back when a filter hides everything.

Deterministic (source pins — the established orbit.html pattern, cf. `1ff7d486083f`).
Run: python3 tests/acceptance/322ecad99c26_jobs_panel_reveal_filter.py
"""
import os
import re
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
ORBIT = _read_deck(REPO)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def body(src, name):
    """The {...} body of `name(){ … }` (brace-matched)."""
    m = re.search(re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    i = m.end()
    depth = 1
    while i < len(src) and depth:
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
        i += 1
    return src[m.end():i - 1]


# ---- A) the created job is REVEALED (never a silent vanish) ------------------
_create = body(ORBIT, "async createJob")
check("A1 createJob exists", bool(_create))
check("A2 an out-of-filter job WIDENS the scope (setScope('all'))",
      '_inScope(job)' in _create and 'setScope("all")' in _create, _create[:200])
check("A3 the create is NAMED (toast with the job id), not swallowed",
      'toast("created "' in _create and "job.id" in _create)
check("A4 _inScope still filters to the session's agent",
      'includes(this.scopeAgent) || j.coordinator === this.scopeAgent' in ORBIT)

# ---- B) a live filter in the pane --------------------------------------------
check("B1 the Jobs header carries a named filter input",
      'id="jobFilter"' in ORBIT and 'aria-label="filter jobs"' in ORBIT)
check("B2 the filter drives a re-render (oninput)",
      bool(re.search(r"jobFilter[\s\S]{0,120}?oninput", ORBIT))
      or "filt.oninput = () => this.render(this.allJobs, this.sj)" in ORBIT)
check("B3 render applies the filter",
      "this.allJobs.filter(j => this._inScope(j) && this._matchFilter(j))" in ORBIT)
_mf = body(ORBIT, "_matchFilter")
check("B4 _matchFilter matches id, status, aim, coordinator and the crew",
      all(k in _mf for k in ("j.id", "j.status", "j.aim", "j.coordinator", "j.agents")))
check("B5 the empty state offers the way back when a filter hides everything",
      "clear the filter to see all jobs" in ORBIT)
check("B6 _filterText reads the field (one reader, one tester)",
      body(ORBIT, "_filterText").count('$("jobFilter")') == 1)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
