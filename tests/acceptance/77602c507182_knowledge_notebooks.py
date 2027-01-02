# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (KNOWLEDGE base: GLOBAL, notebook-scoped (JAG-401).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""77602c507182 — KNOWLEDGE base: GLOBAL, notebook-scoped (JAG-401).

Deterministic, stdlib-only, OFFLINE (the URL fetch is stubbed). The knowledge base
is GLOBAL and organised in NOTEBOOKS; it is separate from the per-workspace codebase
index. Exercises: notebook CRUD, sources (path / text / URL), scoped search,
web-discover -> import, status/clear — plus wiring guards.
"""
import os
import sys
import tempfile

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

tmp = tempfile.mkdtemp(prefix="v400-")
os.environ["LONGRUN_CODEBASE_DIR"] = os.path.join(tmp, "codebase")
os.environ["LONGRUN_KNOWLEDGE_DIR"] = os.path.join(tmp, "knowledge")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if (detail and not ok) else ""))


from longrun.memory import knowledge as kb  # noqa: E402

# ---- offline fixtures: stub the URL fetch -----------------------------------
kb.fetch_text = lambda url, *a, **k: ("# %s\n\nFetched knowledge about widgets and gadgets.\n" % url)

doc1 = os.path.join(tmp, "arch.md")
doc2 = os.path.join(tmp, "notes.md")
open(doc1, "w").write("# Architecture\n\nThe parser lives in the loader module.\n")
open(doc2, "w").write("# Notes\n\nRemember the deployment checklist.\n")

kb.clear()

# ---- notebooks --------------------------------------------------------------
nbs = kb.list_notebooks()
check("A1 a default notebook exists out of the box",
      any(n["id"] == "default" for n in nbs), nbs)
nb1 = kb.create_notebook("Web research")
check("A2 create_notebook returns a stable id + name", nb1.get("ok") and nb1.get("name") == "Web research", nb1)
nb2 = kb.create_notebook("Project docs")
check("A3 two named notebooks coexist", len(kb.list_notebooks()) == 3, [n["name"] for n in kb.list_notebooks()])
kb.rename_notebook(nb1["id"], "Web research v2")
check("A4 rename_notebook updates the name",
      any(n["id"] == nb1["id"] and n["name"] == "Web research v2" for n in kb.list_notebooks()))

# ---- sources into notebooks -------------------------------------------------
a = kb.add_source(nb1["id"], doc1)
check("B1 add_source indexes a local doc into a notebook", a.get("ok") is True and a.get("chunks", 0) >= 1, a)
t = kb.add_text(nb1["id"], "Deploy notes", "Kubernetes rollout uses blue green deployment strategy.")
check("B2 add_text stores a pasted note", t.get("ok") is True and t.get("chunks", 0) >= 1, t)
u = kb.add_source(nb1["id"], "https://example.com/guide")
check("B3 add_source accepts a URL (fetch stub)", u.get("ok") is True and u.get("kind") == "url", u)
multi = kb.add_sources(nb2["id"], doc2 + "\n" + doc1)
check("B4 add_sources takes a multi-line list", multi.get("ok") is True and multi.get("added") == 2, multi)
check("B5 sources are listed per notebook",
      all(s["notebook"] == nb1["id"] for s in kb.list_sources(nb1["id"])) and
      all(s["notebook"] == nb2["id"] for s in kb.list_sources(nb2["id"])))

# ---- scoped search ----------------------------------------------------------
hit1 = kb.search("parser loader", notebook=nb1["id"])
check("C1 search finds a source inside its notebook", bool(hit1["results"]) and hit1["results"][0]["notebook"] == nb1["id"], hit1)
check("C2 search can be scoped to ONE notebook (nb2 can't see nb1's chunks)",
      all(r["notebook"] == nb2["id"] for r in kb.search("kubectl blue green", notebook=nb2["id"])["results"]))
allhit = kb.search("parser")
check("C3 an unscoped search spans every notebook", bool(allhit["results"]))

# ---- discover (web -> candidate URLs -> import) -----------------------------
kb.SEARCH = lambda q, n: ([{"title": "Widget guide", "url": "https://ex.com/w"},
                           {"title": "Gadget ref", "url": "https://ex.com/g"}], "stub", [])
disc = kb.discover("widgets")
check("D1 discover returns candidate URLs (no import yet)",
      disc.get("ok") and len(disc.get("candidates", [])) == 2 and disc["candidates"][0]["url"] == "https://ex.com/w", disc)
imp = kb.import_candidates(nb1["id"], [c["url"] for c in disc["candidates"]])
check("D2 import_candidates adds each URL as a source in the notebook",
      imp.get("ok") and imp.get("added") == 2, imp)
check("D3 the imported URLs are searchable in that notebook",
      any(r["source"].startswith("src:") or "example" in (r.get("ref") or "")
          for r in kb.search("widgets gadgets", notebook=nb1["id"])["results"]) or
      any("ex.com" in (s.get("ref") or "") for s in kb.list_sources(nb1["id"])))

# ---- remove / delete / status ----------------------------------------------
sid = a["source_id"]
kb.remove_source(sid)
check("E1 remove_source drops it from the notebook",
      not any(s["id"] == sid for s in kb.list_sources(nb1["id"])))
kb.delete_notebook(nb2["id"])
check("E2 delete_notebook removes the notebook and its sources",
      not any(n["id"] == nb2["id"] for n in kb.list_notebooks()) and
      not any(s["notebook"] == nb2["id"] for s in kb.list_sources()))
check("E3 the default notebook cannot be deleted", kb.delete_notebook("default").get("ok") is False)
st = kb.status()
check("E4 status reports notebooks + sources + chunks",
      st["notebooks"] >= 2 and st["sources"] >= 1 and st["chunks"] > 0, st)

# ---- wiring guards ----------------------------------------------------------
apiv02 = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
registry = open(os.path.join(REPO, "src", "longrun", "tools", "registry.py"), encoding="utf-8").read()
toolsyaml = open(os.path.join(REPO, "config", "tools.yaml"), encoding="utf-8").read()
webui = _read_spa(REPO)

check("G1 the API exposes /api/knowledge (notebooks + sources + discover)",
      "/api/knowledge/notebooks" in apiv02 and "/api/knowledge/sources" in apiv02
      and "/api/knowledge/discover" in apiv02 and "/api/knowledge/search" in apiv02)
check("G2 a `knowledge` agent tool exists", '"knowledge":' in registry)
check("G3 config/tools.yaml enables the knowledge tool", "knowledge:" in toolsyaml)
check("G4 the WebUI has the notebook UI + discover",
      'id="kbNotebooks"' in webui and 'id="kbDiscoverQ"' in webui
      and "function kbDiscover(" in webui and "function kbImport(" in webui)
# 2026-12-18 (operator): the session ⋮ is a door to THAT row's session notebook, and a
# rejected mutating action must SAY so instead of looking like success.
check("G5 the session ⋮ menu opens THAT session's notebook",
      '<button data-a="knowledge">Knowledge</button>' in webui
      and 'if (a === "knowledge") { closeSessMenu(); openSessionNotebook(s.id); return; }' in webui
      and "async function openSessionNotebook(sid)" in webui
      and "r.dataset.owner === owner" in webui)
_KB_ERR_OPS = ['function _kbErr(', '_kbErr("create notebook"', '_kbErr("rename notebook"',
               '_kbErr("delete notebook"', '_kbErr("remove source"', '_kbErr("clear knowledge base"']
check("G6 every mutating knowledge handler surfaces a failure",
      all(s in webui for s in _KB_ERR_OPS))

# ---- H. retrieval tuning is CONFIG, read live (2026-12-18) -------------------
# Operator: "NO HARDCODE EVERYWHERE … shall be synced real time with config files".
from longrun.memory import indexcfg as _icfg  # noqa: E402

_TUNING = ["knowledge_auto_preview_chars", "knowledge_route_terms", "knowledge_route_min_cov",
           "knowledge_route_min_margin", "knowledge_lex_window_mult", "knowledge_lex_window_min",
           "knowledge_semantic_window_mult", "knowledge_semantic_window_min",
           "knowledge_min_cos", "knowledge_read_chars", "knowledge_read_max_chars",
           "knowledge_bm25_text", "knowledge_bm25_name", "knowledge_bm25_path",
           "knowledge_tool_max_chars", "knowledge_tool_k_max", "embed_timeout_s",
           "codeindex_fresh_window_s", "autoidx_startup_delay_s", "autoidx_poll_min_s",
           "autoidx_poll_max_s"]
check("H1 every retrieval-tuning key ships in DEFAULT_CONFIG",
      all(k in _icfg.DEFAULT_CONFIG for k in _TUNING),
      [k for k in _TUNING if k not in _icfg.DEFAULT_CONFIG])
# The config file is the tracked base: every key must also be VISIBLE there, so the
# operator can edit it without reading the code.
import yaml as _yaml  # noqa: E402
_cfg_file = _yaml.safe_load(open(os.path.join(REPO, "config", "index.yaml"), encoding="utf-8"))
check("H2 every tuning key is a row of config/index.yaml",
      all(k in _cfg_file for k in _TUNING),
      [k for k in _TUNING if k not in _cfg_file])


def _tune(key, value):
    return _icfg.save_config({key: value})


check("H3 a changed value is in effect on the NEXT read (no cache, no restart)",
      _icfg.tuning_int("knowledge_route_terms", 10) == 10
      and _tune("knowledge_route_terms", 7) is not None
      and _icfg.tuning_int("knowledge_route_terms", 10) == 7
      and _tune("knowledge_route_terms", 10) is not None
      and _icfg.tuning_int("knowledge_route_terms", 10) == 10)
# The read cap must come from the config, not from the old 50000 literal.
_long_path = os.path.join(tmp, "long_probe.md")
open(_long_path, "w").write("# Long\n\n" + ("filler sentence about widgets. " * 300))
lt = kb.add_source("default", _long_path)
check("H4 setup: a long source is indexed", lt.get("ok") is True, lt)
_tune("knowledge_read_max_chars", 120)
capped = kb.read_source(_long_path, notebook="default")
check("H5 read_source obeys the config cap, not a literal",
      capped.get("ok") is True and 0 < len((capped.get("text") or "")) <= 120,
      (capped.get("ok"), len(capped.get("text") or "")))
_tune("knowledge_read_max_chars", 50000)
back = kb.read_source(_long_path, notebook="default")
check("H6 raising the cap back returns the full text again",
      back.get("ok") is True and len((back.get("text") or "")) > 120,
      len(back.get("text") or ""))
kb.remove_source(lt.get("source_id"))

print("----")
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
