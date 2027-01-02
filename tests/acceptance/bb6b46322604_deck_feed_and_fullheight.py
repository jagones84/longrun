#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (Control deck: feed never void, lone panels fill the page.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""bb6b46322604 — Control deck: feed never void, lone panels fill the page.

  A  Feed paints the backlog first (SSE `backlog` replay + GET
     /api/feed/recent fallback), live events prepend through ONE line()
     helper, and an explicit empty state replaces the void.
  B  Single-panel view lifts every stacked-board height cap (agents
     scroll, routines, feed, org canvas, constellation body) so a lone
     diagram fills the page; row grips are gone and charts get a resize
     refit on every view switch.
  C  Stacked board keeps its order (agents, routines, jobs, org, const,
     feed) and its row resizing — the grip builder looks inside
     .deckBody (the 7fe5458e44a9 rail moved rows there; the old selector matched
     nothing).

Deterministic: static source contract, no server, no model, no network.
Run: python3 tests/acceptance/bb6b46322604_deck_feed_and_fullheight.py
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


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


ORBIT = _read_deck(REPO)

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---------------- A: feed never void ----------------------
check("A1 SSE backlog replay is consumed",
      'addEventListener("backlog"' in ORBIT and "paintBacklog" in ORBIT)
check("A2 JSON backlog fallback on open and on stream error",
      ORBIT.count("/api/feed/recent?limit=40") >= 2)
check("A3 ONE line helper for backlog + live (no second truth)",
      "line(kind, d)" in ORBIT and ORBIT.count("insertAdjacentHTML(\"afterbegin\"") == 1)
check("A4 explicit empty states, never a bare void",
      "no events yet" in ORBIT and "feed unreachable" in ORBIT)

# ---------------- B: lone panel fills the page ----------------------
for label, frag in [
    ("agents scroll cap lifted", "main.view-one .panel.ag .scroll{max-height:none}"),
    ("routines cap lifted", "main.view-one #routines{max-height:none !important}"),
    ("feed cap lifted", "main.view-one #feed{max-height:none}"),
    ("org canvas fills", "main.view-one .orgwrap{min-height:0;flex:1 1 auto}"),
    ("constellation body fills", "main.view-one .panel.cpanel .cbody{height:auto;min-height:0;flex:1 1 auto}"),
    ("saved row heights ignored alone", "main.view-one .grid2{height:100% !important;min-height:0"),
]:
    check("B " + label, frag in ORBIT)
check("B charts refit after every view switch",
      'window.dispatchEvent(new Event("resize"))' in ORBIT)

# ---------------- C: ordered stack + grips ----------------------
# b393ef4ac309: compare the SECTION markup, not any CSS mention of the same data-panel (the
# view-cols width rules name agents/org/jobs/const/feed near the top of the file, which
# made a raw first-occurrence comparison meaningless).
panels = ['<section class="panel ag" data-panel="agents"',
          '<section class="panel" data-panel="routines"',
          '<section class="panel" data-panel="jobs"',
          '<section class="panel" data-panel="org"',
          '<section class="panel cpanel" id="constPanel" data-panel="const"',
          '<section class="panel" data-panel="feed"']
pos = [ORBIT.index(m) for m in panels]
check("C1 stacked order agents, routines, jobs, org, const, feed",
      pos == sorted(pos), pos)
check("C2 rail names the same six panes in the same order",
      [ORBIT.index('data-view="%s"' % v) for v in
       ["agents", "routines", "jobs", "org", "const", "feed"]] ==
      sorted([ORBIT.index('data-view="%s"' % v) for v in
              ["agents", "routines", "jobs", "org", "const", "feed"]]))
check("C3 row grips build inside .deckBody (7fe5458e44a9 rail moved rows)",
      "main .deckBody > .grid2" in ORBIT)

print("---")
ok = sum(results)
print("\nv619: %d/%d PASS" % (ok, len(results)))
raise SystemExit(0 if ok == len(results) else 1)
