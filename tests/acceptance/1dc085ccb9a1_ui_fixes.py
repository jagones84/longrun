# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (UI/config fixes (JAG-403 follow-up).) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""1dc085ccb9a1 — UI/config fixes (JAG-403 follow-up).

Stdlib-only, deterministic. Covers the four points the user raised:

  A) embedding models live in a PERSONAL config file (config/embedding.yaml),
     not a hardcoded Python list; add/remove persist in the overlay
  B) the knowledge sources list renders URLs as hyperlinks, opens files/images/
     PDFs, and is a bounded scrollable window
  C) NO hardcoded fallback chains (routing defaults + config + UI)
  D) thinking effort auto-saves and a non-thinking model that rejects
     `reasoning_effort` is retried WITHOUT the field (never crashes)
"""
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


def _read_console(_root):
    """console.html plus its extracted assets as one source string (M4).

    Same contract as _read_deck(): console.css + console.js, wrapped in
    <style>/<script> tags so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "console.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not _rel.startswith("/assets/console"):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)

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

tmp = tempfile.mkdtemp(prefix="v403-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(tmp, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(tmp, "graphs")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(tmp, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(tmp, "runs")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(tmp, "costs")
os.environ["LONGRUN_EMBEDDING_DIR"] = os.path.join(tmp, "embedding")
for d in ("cfg", "sessions", "graphs", "edits", "runs", "costs", "embedding"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if (detail and not ok) else ""))


HTML = _read_spa(REPO)

# ------------------------------------------------------------------ A) catalogue
from longrun.memory import embedcfg  # noqa: E402

cat_path = os.path.join(REPO, "config", "embedding.yaml")
check("A1 the catalogue lives in config/embedding.yaml", os.path.isfile(cat_path))
check("A2 the catalogue is loaded (>= 8 models from the file)", len(embedcfg.MODELS) >= 8,
      "n=%d" % len(embedcfg.MODELS))
check("A3 only a SMALL built-in fallback is hardcoded (the basics)",
      len(embedcfg.BASIC) <= 3, "basic=%d" % len(embedcfg.BASIC))

embedcfg.add_model({"id": "custom:1dc085ccb9a1/8b", "dim": 512, "price_per_mtok": 0.01,
                    "label": "V403 custom"})
check("A4 add_model persists into all_models()",
      any(m["id"] == "custom:1dc085ccb9a1/8b" for m in embedcfg.all_models()))
embedcfg.remove_model("custom:1dc085ccb9a1/8b")
check("A5 remove_model drops a personal model",
      not any(m["id"] == "custom:1dc085ccb9a1/8b" for m in embedcfg.all_models()))

embedcfg.remove_model("openai:text-embedding-3-small")
check("A6 remove_model hides a shipped model (personal override)",
      not any(m["id"] == "openai:text-embedding-3-small" for m in embedcfg.all_models()))
embedcfg.add_model({"id": "openai:text-embedding-3-small", "dim": 1536,
                    "price_per_mtok": 0.02, "label": "re-enabled"})
check("A7 add_model re-enables a hidden shipped model",
      any(m["id"] == "openai:text-embedding-3-small" for m in embedcfg.all_models()))

# ------------------------------------------------------------------ B) sources UI
check("B1 the sources list renders URLs as real hyperlinks",
      'target="_blank" rel="noopener noreferrer"' in HTML and "_kbSourceRow" in HTML)
check("B2 a file/text source opens via kbopen + _kbOpenRef",
      # d7acd3275bf7 re-pin: the row keeps `kbopen` as one of its classes (now next to the
      # shared `.kb-main` layout class), so the wiring assertion is the attribute.
      'kbopen" data-ref="' in HTML and "function _kbOpenRef(" in HTML)
check("B3 images open in the image window and PDFs in the viewer",
      "_isImage(ref)" in HTML and "\\.pdf$/i.test(ref)" in HTML)
check("B4 the list is bounded by a row cap, not a nested scroll window",
      # d7acd3275bf7 re-pin: the 320px inner window became the panel's single scroll
      # (operator: "vedi che schifo di disordine?"). The DOM is still bounded.
      "const LIMIT = 200" in HTML and ".kb-list { max-height" not in HTML)

# ------------------------------------------------------------------ C) no fallbacks
from longrun.model import routing  # noqa: E402

check("C1 routing defaults have NO hardcoded fallbacks",
      routing.DEFAULT_CONFIG.get("default_fallbacks") == []
      and all(not r.get("fallbacks") for r in routing.DEFAULT_CONFIG.get("roles", {}).values()))
_route_txt = open(os.path.join(REPO, "config", "routing.yaml"), encoding="utf-8").read()
check("C2 config/routing.yaml ships empty fallbacks",
      "default_fallbacks: []" in _route_txt and "fallbacks: []" in _route_txt
      and "- nex" not in _route_txt and "- qwen" not in _route_txt)
check("C3 the WebUI no longer prints an unexplained fallback chain",
      '· fallback: <b>' not in HTML and "no fallback chain" in HTML)

# ------------------------------------------------------------------ D) thinking effort
from longrun.model import rllm  # noqa: E402
from longrun.core import server  # noqa: E402

_orig_re = rllm.reasoning_effort
rllm.reasoning_effort = lambda: "high"
try:
    check("D1 thinking effort ON adds reasoning_effort (no regression)",
          rllm.completion_body("m", [], False).get("reasoning_effort") == "high")
    check("D2 no_reasoning=True omits the field even when effort is ON",
          "reasoning_effort" not in rllm.completion_body("m", [], False, no_reasoning=True))
finally:
    rllm.reasoning_effort = _orig_re

# D3: router_stream accepts no_reasoning
import inspect  # noqa: E402
check("D3 router_stream accepts a no_reasoning flag",
      "no_reasoning" in inspect.signature(rllm.router_stream).parameters)

# D4/D5: source wiring for the retry + auto-save UI
srv_src = open(os.path.join(REPO, "src", "longrun", "core", "server.py"), encoding="utf-8").read()
check("D4 stream_with_fallback retries the same model without reasoning_effort",
      "no_reasoning" in srv_src and "attempts = (False, True)" in srv_src)
check("D5 the WebUI auto-saves thinking effort (no manual button)",
      # JAG-425: onchange -> the delegated data-change binding.
      'id="reOn" type="checkbox" data-change="saveReasoning"' in HTML
      and 'id="reEffort" data-change="saveReasoning"' in HTML
      and "save thinking effort" not in HTML)

# D6: behavioural — a model rejecting reasoning_effort must NOT crash the turn.
_calls = []


def _fake_router(messages, model, on_delta, timeout=300, usage=None, guard=None,
                 cancel=None, no_reasoning=False, max_tokens=None,
                 temperature=None, seed=None, tools=None):
    # `temperature`/`seed`/`tools` mirror the real `router_stream` signature (B-5/dd4eb28a7da4,
    # native tool calling 06799a9a0ea2); without them the stub raised TypeError at CALL time.
    _calls.append(no_reasoning)
    if not no_reasoning:
        raise RuntimeError("400: reasoning_effort not supported by this model")
    return "ANSWER", ""


_orig_stream = server.router_stream
_orig_re2 = server.reasoning_effort
server.router_stream = _fake_router
server.reasoning_effort = lambda: "high"
try:
    answer, think, used = server.stream_with_fallback(
        [{"role": "user", "content": "hi"}], "m1", "chat", lambda ch, t: None)
    check("D6 a non-thinking model is retried without the field (never crashes)",
          answer == "ANSWER" and _calls == [False, True], "calls=%s" % _calls)
finally:
    server.router_stream = _orig_stream
    server.reasoning_effort = _orig_re2

# ------------------------------------------------------------------ E) persistence
# The thinking-effort setting must SURVIVE a restart: it is written to the sparse
# tools overlay and merged back on reload. (Regression: `reasoning` was missing
# from the overlay diff/merge key lists, so it silently reset on every restart.)
from longrun.tools import registry as REG  # noqa: E402

_orig_overlay = REG.OVERLAY_YAML
REG.OVERLAY_YAML = os.path.join(tmp, "tools.overlay.yaml")
try:
    REG.save_config({**REG.load_config(), "reasoning": {"enabled": True, "effort": "low"}})
    REG.load_config(reload=True)
    check("E1 thinking effort persists across a reload (survives restart)",
          (REG.load_config().get("reasoning") or {}).get("effort") == "low",
          str(REG.load_config().get("reasoning")))
    check("E2 the persisted effort is used by the request body builder",
          rllm.completion_body("m", [], False).get("reasoning_effort") == "low")
finally:
    REG.OVERLAY_YAML = _orig_overlay
    REG.load_config(reload=True)

# ------------------------------------------------------------------ F) UI polish
# F1: "clear whole knowledge base" ALWAYS asks (force), even with the skip flag set.
check("F1 the whole-KB clear always confirms (force=true)",
      'confirmDelete("Delete the WHOLE knowledge base' in HTML and ", true))) return;" in HTML
      and "function confirmDelete(message, force)" in HTML)
# F2: knowledge headings use the SAME style as every other settings tab.
check("F2 the settings h2 selector is descendant (wrappers don't break it)",
      "#settingsWin .sw-main .sw-cat h2 {" in HTML
      and "#settingsWin .sw-main .sw-cat > h2" not in HTML)
# F3: one merged research bar with an auto/manual checkbox.
check("F3 discover + research merged into ONE topic bar + auto checkbox",
      'id="kbDiscoverQ"' in HTML and 'id="kbAutoMode"' in HTML
      and "function kbResearchGo(" in HTML and 'id="researchQ"' not in HTML)
check("F3b the auto options are revealed only in auto mode",
      'id="kbAutoOpts" hidden' in HTML and "function kbResearchMode(" in HTML)
# F4: the Search card sits right below "Knowledge · global".
check("F4 Search is above Notebooks in the markup order",
      # d7acd3275bf7 re-pin: the heading is "Search" now (the tooltip says what it searches;
      # "Search knowledge" inside the Knowledge panel repeated the panel name).
      0 <= HTML.index('>Search</h2>') < HTML.index('<details class="card" id="kbNbBox">'))
# F5: a skill opens in the EDITOR (not a separate modal).
check("F5 skills open in the file editor",
      "function openSkillInEditor(" in HTML and "openInEditor(d.abspath" in HTML
      and "skillView" not in HTML and "closeSkillView" not in HTML)
_skl = open(os.path.join(REPO, "src", "longrun", "memory", "skills.py"), encoding="utf-8").read()
check("F5b the skills API exposes an absolute path for the editor",
      '"abspath": sp' in _skl)
# F6: knowledge search results are clickable (URLs open in a tab, files in the editor).
check("F6 knowledge search results are wired to _kbOpenRef",
      'class="ctxitem kbopen"' in HTML and 'box.querySelectorAll(".kbopen")' in HTML)
# F7: the files list is clickable + bounded like the sources list.
check("F7 the notebook files list is clickable + bounded",
      # d7acd3275bf7 re-pin: same row grammar as a source row (kb-main kbopen) and the DOM
      # is bounded by the row cap, not by a second scroll window.
      'class="kb-main kbopen" href="#" data-ref="\' + _attr(f.path)' in HTML
      and "const LIMIT = 200" in HTML)

# ------------------------------------------------------------------ G) M3 modules
# G1: the delegated dispatcher resolves window[name]; ES modules have NO globals,
# so every data-call/data-change/data-key-fn target (and every inline on* handler
# name) must be re-exposed via Object.assign(window, {...}) / window.X = ...
# — otherwise every bar/panel button is dead at click time (the M3 regression).
import re as _re  # noqa: E402
import glob as _glob  # noqa: E402
_spa_all = HTML + "\n" + "\n".join(
    open(p, encoding="utf-8").read()
    for p in _glob.glob(os.path.join(REPO, "webui", "assets", "*.js")))
_targets = set(_re.findall(r'data-(?:call|change|key-fn)="([A-Za-z_$][\w$]*)"', _spa_all))
_targets |= set(_re.findall(r'data\.(?:call|change|keyFn)\s*=\s*["\']([A-Za-z_$][\w$]*)["\']', _spa_all))
for _m in _re.finditer(r'on(?:click|change|input|submit|keydown|keyup|focus|blur)="([^"]+)"', _spa_all):
    _targets |= {i for i in _re.findall(r"([A-Za-z_$][\w$]*)\s*\(", _m.group(1))
                 if i not in ("event", "return", "if", "for", "while", "this")}
_declared = set(_re.findall(r"(?:^|\n)\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", _spa_all))
_exposed = set(_re.findall(r"window\.([A-Za-z_$][\w$]*)\s*=[^=]", _spa_all))
for _m in _re.finditer(r"Object\.assign\(window,\s*\{([^}]*)\}", _spa_all):
    _exposed |= {t.strip() for t in _m.group(1).split(",") if t.strip()}
_missing = sorted(n for n in _targets & _declared if n not in _exposed)
check("G1 every delegated/inline target is exposed on window (M3: no implicit globals)",
      not _missing, _missing[:8])

# G2 (M4): same no-implicit-globals contract for the split orbit deck and the
# console page — their markup/modules must expose every delegated/inline
# target on window, and the classic-script bridges must survive the split.
_deck_all = _read_deck(REPO)
_deck_all += "\n" + "\n".join(
    open(p, encoding="utf-8").read()
    for p in _glob.glob(os.path.join(REPO, "webui", "assets", "orbit", "*.js")))
_con_all = _read_console(REPO)
_con_all += "\n" + open(os.path.join(REPO, "webui", "assets", "console.js"),
                        encoding="utf-8").read()
_mod_all = _deck_all + "\n" + _con_all
_targets2 = set(_re.findall(r'data-(?:call|change|key-fn)="([A-Za-z_$][\w$]*)"', _mod_all))
_targets2 |= set(_re.findall(r'data\.(?:call|change|keyFn)\s*=\s*["\']([A-Za-z_$][\w$]*)["\']', _mod_all))
for _m in _re.finditer(r'on(?:click|change|input|submit|keydown|keyup|focus|blur)="([^"]+)"', _mod_all):
    _targets2 |= {i for i in _re.findall(r"([A-Za-z_$][\w$]*)\s*\(", _m.group(1))
                  if i not in ("event", "return", "if", "for", "while", "this")}
_declared2 = set(_re.findall(r"(?:^|\n)\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", _mod_all))
_exposed2 = set(_re.findall(r"window\.([A-Za-z_$][\w$]*)\s*=[^=]", _mod_all))
for _m in _re.finditer(r"Object\.assign\(window,\s*\{([^}]*)\}", _mod_all):
    _exposed2 |= {t.strip() for t in _m.group(1).split(",") if t.strip()}
_missing2 = sorted(n for n in _targets2 & _declared2 if n not in _exposed2)
check("G2 orbit/console modules: no implicit globals (delegated/inline targets exposed)",
      not _missing2, _missing2[:8])
check("G3 the classic-script bridges survive the split (esc/short/clearOrbitSession/__orbitApp)",
      {"esc", "short"} <= _exposed2
      and "function clearOrbitSession(" in _deck_all
      and "window.__orbitApp" in _deck_all)

print("---")
ok = sum(results)
print("%d/%d checks passed" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)