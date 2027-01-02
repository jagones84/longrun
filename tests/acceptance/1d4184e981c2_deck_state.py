#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (the Control deck's views are SERVER state, and the selection is shared.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""1d4184e981c2 — the Control deck's views are SERVER state, and the selection is shared.

The deck kept its views only in `localStorage`, which is per ORIGIN: the app is served
on `:8790` (http) and `:8791` (https), from the LAN and from Tailscale, so a view built
on one entry point looked "reset" on another and vanished with site data. The operator
asked twice ("non salva i pannelli che aggiungo alla view… dove sono salvate le config
utente grafiche?").

Contract:
  A) `core/deck_views.py` validates on read AND write and never loses the default.
  B) `/api/orbit/views` is served on GET and accepted on POST.
  C) the deck hydrates from the server and keeps localStorage only as a mirror.
  D) the view bar states where the state lives, and tells the truth when a write fails.
  E) picking an agent in Agents/Org focuses the constellation too (one selection).

Run: python tests/acceptance/1d4184e981c2_deck_state.py
"""
import json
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
TMP = tempfile.mkdtemp(prefix="v760_")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GRAPHS_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_THREADS_DIR"] = os.path.join(TMP, "threads")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
for d in ("cfg", "sessions", "graphs", "threads", "data"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.core import deck_views as DV          # noqa: E402

API = src("src", "longrun", "core", "httpapi.py")
ORBIT = _read_deck(REPO)

# ---- A. the store -------------------------------------------------------------
check("A1 an absent file answers the shipped default",
      DV.get() == {"revision": 0,
                   # 368201b: the operator-approved official desk is four panels
                   # (Agents | Jobs | Org chart | Constellation), not the old three.
                   "views": [{"id": "v-desk", "name": "Desk",
                              "panels": ["agents", "jobs", "org", "const"]}],
                   "active": "view:v-desk"})
saved = DV.save({"views": [{"id": "v-a", "name": "Ops", "panels": ["agents", "const"]},
                           {"id": "v-b", "name": "Flow", "panels": ["jobs", "feed"]}],
                 "active": "view:v-b"})
check("A2 a valid document roundtrips and bumps the revision",
      saved["revision"] == 1 and DV.get() == saved
      and saved["active"] == "view:v-b")
check("A3 unknown panels are dropped, the view survives",
      DV.save({"views": [{"id": "v-c", "name": "x",
                          "panels": ["agents", "nope", "agents"]}]})["views"][0]["panels"] == ["agents"])
for bad, why in (
        ({"views": []}, "empty views"),
        ({"views": [{"id": "", "panels": ["agents"]}]}, "no id"),
        ({"views": [{"id": "v1", "panels": []}]}, "no panel"),
        ({"views": [{"id": "v1", "panels": ["agents"]},
                    {"id": "v1", "panels": ["jobs"]}]}, "duplicate ids"),
        ({"views": [{"id": "v%d" % i, "panels": ["agents"]} for i in range(DV.MAX_VIEWS + 1)]},
         "too many views")):
    try:
        DV.save(bad)
        ok = False
    except ValueError:
        ok = True
    check("A4 refuses %s" % why, ok)
check("A5 a view is capped to six panels",
      len(DV.save({"views": [{"id": "v-cap", "name": "cap",
                              "panels": list(DV.PANELS) + ["agents"]}]})["views"][0]["panels"]) == 6)
with open(DV.VIEWS_FILE, "w", encoding="utf-8") as fh:
    fh.write("{not json")
check("A6 a corrupt file falls back to the default instead of raising",
      DV.get()["views"][0]["id"] == "v-desk")

# ---- B. the route -------------------------------------------------------------
check("B1 GET /api/orbit/views is served next to the sidebar order",
      "deck_views.handle(\"GET\", path)" in API and '"/api/orbit/views"' in API)
check("B2 POST /api/orbit/views is dispatched with the body",
      "deck_views.handle(\"POST\", path, self._body())" in API)
check("B3 the store lives under DATA_DIR",
      'os.path.join(paths.DATA_DIR, "orbit_views.json")' in src("src", "longrun", "core", "deck_views.py"))

# ---- C. the client ------------------------------------------------------------
check("C1 the deck hydrates from the server on boot",
      "this.hydrateViews();" in ORBIT and "/api/orbit/views" in ORBIT)
check("C2 the server wins, localStorage stays the mirror",
      "localStorage.setItem(\"orbit_views_v1\"" in ORBIT
      and "this.api.post(\"/api/orbit/views\"" in ORBIT)
check("C3 a browser copy is pushed up once when the server has none",
      "if (virgin && local) { this.saveViews(); return; }" in ORBIT)

# ---- D. the UI states it ------------------------------------------------------
check("D1 the view bar names the store",
      'id="viewStore"' in ORBIT and "orbit_views.json" in ORBIT
      and "~/.longrun/data" in ORBIT)
check("D2 a failed write turns the chip red and says the browser is the only copy",
      "not saved · browser only" in ORBIT and "#viewBar .vsync.bad" in ORBIT)

# ---- E. one selection ---------------------------------------------------------
check("E1 the constellation follows the Agents/Org selection",
      "this.tac.selectSession(sid);" in ORBIT and "selectSession(sid){" in ORBIT)
check("E2 a plain chat session is pinned through the existing path",
      "this.ensureSession(sid).then(() => {" in ORBIT)
check("E3 the org sync is still there (it must not be replaced)",
      "this.org.selectNode(sid, scroll);" in ORBIT)

print("\nv760: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
