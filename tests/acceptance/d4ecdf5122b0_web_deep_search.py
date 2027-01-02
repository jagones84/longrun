#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (`web.deep_search`: the agent's DEEP WEB RESEARCH, named and wired.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""d4ecdf5122b0 — `web.deep_search`: the agent's DEEP WEB RESEARCH, named and wired.

Live report 2026-12-03 (session `telegram`). Asked *"are there skills online better
than this one?"*, the agent had only `web.search` (title + URL + a 300-char
snippet) and `web.fetch` (one page), so it judged on snippets and spent several
turns running search+read by hand. A research PIPELINE already shipped
(`longrun.research.run`: plan → 1/2/3 rounds of search+read → cited summary →
notebook import) but it was reachable ONLY through `POST /api/knowledge/research`
— never as a tool. This pins the new agent-facing action:

  A) the name is ONE name everywhere: the `web` schema advertises `deep_search`,
     the canonical tool is `web.deep_search`, the native wire name round-trips,
     and the effect is declared;
  B) the handler runs the real `research` executor (stubbed here) and returns
     the SOURCES it read plus the SUMMARY — not snippets;
  C) depth controls the number of rounds; a missing query is a clean refusal;
  D) the Knowledge panel's user-visible labels now say "deep search".

Deterministic and offline: search / fetch / LLM are stubbed; temp dirs only.
Run: python3 tests/acceptance/d4ecdf5122b0_web_deep_search.py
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

TMP = tempfile.mkdtemp(prefix="v1518-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CODEBASE_DIR"] = os.path.join(TMP, "codebase")
os.environ["LONGRUN_KNOWLEDGE_DIR"] = os.path.join(TMP, "knowledge")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_EMBEDDING_DIR"] = os.path.join(TMP, "embedding")
for d in ("data", "codebase", "knowledge", "sessions", "cfg", "embedding"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as REG          # noqa: E402
from longrun.research import executor as EX        # noqa: E402
from longrun.tools import tools as T               # noqa: E402

REG._external_tools = lambda: {}                   # never spawn an MCP server

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


# ---- A. ONE name: schema, canonical, wire, effect -----------------------------
_web_schema = REG.TOOL_SCHEMAS["web"]
check("A1 the web schema advertises the deep_search action",
      "deep_search" in (_web_schema["properties"]["action"]["enum"] or []),
      _web_schema["properties"]["action"].get("enum"))
check("A2 the action takes depth / notebook / max_rounds",
      all(k in _web_schema["properties"] for k in ("depth", "notebook", "max_rounds")),
      list(_web_schema["properties"]))
check("A3 the canonical tool name is web.deep_search",
      REG.canonical_name("web", {"action": "deep_search"}) == "web.deep_search",
      REG.canonical_name("web", {"action": "deep_search"}))
check("A4 the name is in the public catalogue",
      "web.deep_search" in REG.tool_names())
_eff = REG.effect_row("web.deep_search") or {}
check("A5 its effect is declared (appends to a knowledge notebook)",
      _eff.get("effect") == "append" and _eff.get("writes") == ["knowledge"]
      and _eff.get("reads") == ["network"], _eff)
_wire = REG._wire_tool_name("web.deep_search")
REG.openai_tools(limit=None)   # emitting the native list is what fills the wire map
check("A6 the provider wire name round-trips (dot is illegal on the wire)",
      _wire == "web__deep_search" and REG.canonical_tool_name(_wire) == "web.deep_search",
      _wire)


# ---- B. the handler runs the executor and returns sources + summary ----------
_URLS = ["https://example.com/a", "https://example.com/b", "https://example.com/c"]


def _stub_search(query, n):
    if "expanded" in query or "deep-dive" in query:
        return ([{"title": "more " + u, "url": u + "?2", "snippet": "s"} for u in _URLS],
                "stub", [])
    return ([{"title": "page " + u, "url": u, "snippet": "s"} for u in _URLS], "stub", [])


def _stub_fetch(url):
    return "# " + url + "\n\nA real body that says something useful. " + ("lorem " * 60)


def _stub_llm(prompt, model, timeout=30):
    return {"summary": "CITED SUMMARY: A beats B [page](https://example.com/a)."}


EX.SEARCH = _stub_search
EX.fetch_text = _stub_fetch
EX.LLM = _stub_llm

_res = T._web({"action": "deep_search", "query": "which diagram skill is best",
               "depth": "shallow", "notebook": "default"}, "v1518run")
check("B1 a shallow deep_search succeeds", _res.get("ok") is True, _res.get("error"))
check("B2 it returns the SOURCES it read (not 300-char snippets)",
      len(_res.get("sources") or []) >= 1
      and all(s.get("url", "").startswith("https://example.com/")
              for s in _res["sources"] if s.get("kind") == "url"),
      _res.get("sources"))
check("B3 the cited SUMMARY is returned to the model",
      "CITED SUMMARY" in str(_res.get("summary") or "")
      and "CITED SUMMARY" in str(_res.get("stdout") or ""),
      (_res.get("summary"), str(_res.get("stdout"))[:120]))
check("B4 the model-facing stdout lists the sources with [sN] ids",
      "[s1]" in str(_res.get("stdout") or ""), str(_res.get("stdout"))[:200])
check("B5 the run names its depth and notebook",
      _res.get("depth") == "shallow" and _res.get("notebook") == "default",
      (_res.get("depth"), _res.get("notebook")))

# ---- C. depth controls rounds; a missing query is refused --------------------
_med = T._web({"action": "deep_search", "query": "broad question",
               "depth": "medium", "notebook": "default"}, "v1518med")
check("C1 medium digs 2 rounds (shallow was 1)",
      int(_med.get("rounds") or 0) >= 2, _med.get("rounds"))
_bad = T._web({"action": "deep_search"}, "v1518bad")
check("C2 a missing query is a clean refusal, not a crash",
      _bad.get("ok") is False and "query" in str(_bad.get("error") or ""), _bad)
_aliased = T._web({"action": "research", "query": "x", "depth": "shallow",
                   "notebook": "default"}, "v1518alias")
check("C3 the legacy action spelling still reaches the same handler",
      _aliased.get("backend") == "host(web)" and _aliased.get("depth") == "shallow",
      _aliased.get("backend"))
_nb = T._web({"action": "deep_search", "query": "q", "notebook": "nope-not-a-notebook"},
             "v1518nb")
check("C4 an unknown notebook is refused BEFORE spending the rounds, and names the real ones",
      _nb.get("ok") is False and "no such notebook" in str(_nb.get("error") or "")
      and "default" in str(_nb.get("error") or ""), _nb.get("error"))
check("C5 the web namespace dispatches through the one handler",
      T._DISPATCH.get("web") is T._web)


# ---- D. the Knowledge panel says "deep search" ------------------------------
UI = _read_spa(REPO)
check("D1 the Knowledge panel heading is 'Deep search · web → notebook'",
      "Deep search · web → notebook" in UI and "Research · web → notebook" not in UI)
check("D2 the model picker is 'Deep-search model · web → notebook'",
      "Deep-search model · web → notebook" in UI
      and "Research model · web → notebook" not in UI)
check("D3 the auto-mode button says 'deep search', not 'research'",
      '"🧬 deep search"' in UI and '"🧬 research"' not in UI)
check("D4 the panel points at the agent tool by name",
      "web.deep_search" in UI)

print("\nv1518: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
