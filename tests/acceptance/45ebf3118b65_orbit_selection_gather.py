#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Orbit selection contract: click ONE, the OTHER follows (silently),) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""45ebf3118b65 — the Orbit selection contract: click ONE, the OTHER follows (silently),
and ONE right-click vocabulary on every object.

Operator, 2026-12-02: *"how to click on one and select automatically the other (e.g
agents panel).. how should work? right mouse click to pass from one to a specific part
of the other"* — answered: a LEFT click SELECTS + syncs everywhere; the right-click is
ONE vocabulary in a fixed order; all four links are wired; and the cross-select must
NOT steal focus / spawn a tab / bring the other panel in front.

Deterministic: static contract on src/longrun/orbit/web/orbit.html.
Run: python3 tests/acceptance/45ebf3118b65_orbit_selection_gather.py
"""
import os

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


# ---- A: ONE gather menu, one fixed verb order --------------------------------
VERBS = ['"\\u2197 Open in Sessions"', '"\\u25c6 Show in Agents"', '"\\u25c6 Show in Org chart"',
         '"\\u25c6 Show in Constellation"', '"\\u25c9 Select & centre"', '"\\u29c9 Copy id"']
check("A1 the ONE gather menu exists", "function gatherMenu(ev, app, o){" in ORBIT)
check("A2 the verbs appear in the fixed order",
      all(v in ORBIT for v in VERBS)
      and [ORBIT.find(v) for v in VERBS] == sorted(ORBIT.find(v) for v in VERBS))
check("A3 every object routes its right-click through it (task/job/subjob + job row)",
      ORBIT.count("gatherMenu(ev, window.__orbitApp") >= 3
      and "gatherMenu(ev, app, { agent: ca, id: jid, extra: extra })" in ORBIT)

# ---- B: LEFT click = SILENT select (no view switch, no scroll) ----------------
check("B1 the silent primitive exists (scroll=false)",
      "selectAgentSession(sid){" in ORBIT and "this.agents.focusAgent(sid, false)" in ORBIT)
check("B2 the constellation wires click → the app's silent select",
      "this.tac.onFocus = (a) => { if (a) this.selectAgentSession(a.session); };" in ORBIT
      and "if (this.onFocus) this.onFocus(agent)" in ORBIT
      and "if (this.onFocus) this.onFocus(this.agentById(j.coordinator))" in ORBIT
      and "if (this.onFocus) this.onFocus(this.agentById(s.agent))" in ORBIT)
check("B3 a jobs row selects its coordinator silently",
      "if (this.onSelect) this.onSelect(this._coord(el.dataset.id));" in ORBIT
      and "this.jobs.onSelect = (aid) => {" in ORBIT)

# ---- C: the implicit path never brings another panel in front -----------------
_sil = ORBIT.split("selectAgentSession(sid){")[1].split("}")[0]
check("C1 the silent select never calls applyView (nothing is brought in front)",
      "applyView" not in _sil)

print("---")
print("45ebf3118b65: %d/%d PASS" % (sum(results), len(results)))
raise SystemExit(0 if all(results) else 1)
