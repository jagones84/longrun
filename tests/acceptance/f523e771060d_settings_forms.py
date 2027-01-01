#!/usr/bin/env python3
# PIN-LANE: quarantine (enumeration-ratchet) — config-leaf coverage + WebUI wiring text; new leaves/panels redden it until registered (run 2027-01-01_030636Z)
"""f523e771060d — every config knob is a WebUI object, not hand-typed YAML (JAG-491).

JAG-488 made ``config/*.yaml`` editable as raw text. The operator asked for
*controls*: a checkbox per boolean, a bounded number field, a select per enum, a
repeatable row per hook. This test pins:

  A. schema coverage — every leaf of every config file is either declared in
     ``core.settings`` (a real form) or owned by a documented dedicated panel;
  B. the coercion rules (types, bounds, selects, string lists, repeatable rows);
  C. ``update()`` rejects unknown paths/types and accepts a valid section;
  D. the API + WebUI wiring (endpoint, renderer, advanced per-tool editor);
  E. the Config panel is a backup — every structured form declares its home
     Settings panel and the WebUI routes it there (settings.py `panel`).

Deterministic: no network, no model, no live config write.

Run: python3 tests/acceptance/f523e771060d_settings_forms.py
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

TMP = tempfile.mkdtemp(prefix="sf-v491-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for d in ("data", "sessions"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import settings  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _read(name):
    with open(os.path.join(REPO, name), encoding="utf-8") as f:
        return f.read()


# ---- A) every leaf of every config file is covered --------------------------
def _leaves(doc, prefix=""):
    out = []
    if isinstance(doc, dict):
        for k, v in doc.items():
            path = (prefix + "." + str(k)) if prefix else str(k)
            if isinstance(v, dict):
                out.extend(_leaves(v, path))
            else:
                out.append(path)
    return out


def _prefix_hit(path, prefixes):
    # "*" means "the whole file is owned by that panel".
    return "*" in prefixes or any(path == p or path.startswith(p + ".")
                                  for p in prefixes)


def _schema_paths(file):
    return {f["path"] for s in settings.sections() if s["file"] == file
            for f in s["fields"]}


# 2026-11-15 (10d95fb "feat(market): filter by catalogue, curated macro-areas, and
# the full registry mirror"): the Marketplace is a top-level PAGE whose knobs are
# read SERVER-SIDE — core/market.py (DEFAULTS + config_view), core/market_sync.py
# and core/market_taxonomy.py. There is deliberately NO Settings form: a second
# writer would be a second truth. So the pin names where these leaves ARE
# documented, and still requires the module that reads each leaf to name it — a
# file listed here without a live reader is a failure, not an exemption.
SERVER_ONLY = {
    # a13b688a0617: the egress DESTINATION allowlist is documented IN the config file it
    # ships in (the comment block above `egress:`) and read by the effect-state gate.
    "tools.yaml": {
        "doc": "config/tools.yaml",
        "anchor": "allow_hosts: []           -> OFF",
        "reader": "src/longrun/harness/effect_state.py",
    },
    "market.yaml": {
        "doc": "config/market.yaml",
        "anchor": "# How many `featured: true` items",
        "reader": "src/longrun/core/market.py",
    },
    # 2026-12-19 (spec points 4/3): docs.yaml and preship.yaml are operator/agent
    # files by design — their ONE writer is the file itself (arch_staleness /
    # preship_gate scripts); a Settings form would be a second truth.
    "docs.yaml": {
        "doc": "config/docs.yaml",
        "anchor": "# Documentation freshness",
        "reader": "scripts/arch_staleness.py",
    },
    "preship.yaml": {
        "doc": "config/preship.yaml",
        "anchor": "# Pre-ship gate config",
        "reader": "scripts/preship_gate.py",
    },
    "market_taxonomy.yaml": {
        "doc": "docs/ARCHITECTURE.md",
        "anchor": "config/market_taxonomy.yaml",
        "reader": "src/longrun/core/market_taxonomy.py",
    },
}

missing = []
checked = 0
for name in sorted(os.listdir(os.path.join(REPO, "config"))):
    if not name.endswith((".yaml", ".yml")):
        continue
    text = _read(os.path.join("config", name))
    try:
        import yaml
        doc = yaml.safe_load(text) or {}
    except Exception:  # noqa: BLE001
        doc = {}
    leaves = _leaves(doc)
    # A file whose policy sits under ONE wrapper key (`compaction:`, `jobs:`) is
    # edited by its form UNWRAPPED, so normalise the leaf paths.
    _wrap = {"compaction.yaml": "compaction.", "jobs.yaml": "jobs."}.get(name)
    if _wrap:
        leaves = [ln[len(_wrap):] if ln.startswith(_wrap) else ln
                  for ln in leaves]
    known = _schema_paths(name)
    prefixes = list((settings.DEDICATED.get(name) or {}).keys())
    for leaf in leaves:
        checked += 1
        if leaf in known or _prefix_hit(leaf, prefixes):
            continue
        _so = SERVER_ONLY.get(name)
        if (_so and _so["anchor"] in _read(_so["doc"])
                and leaf in _read(_so["reader"])):
            continue
        missing.append(name + ":" + leaf)
check("A1 every config leaf is a form field or a documented dedicated panel",
      not missing, missing)
check("A2 the audit actually walked the config store", checked >= 25, checked)

# ---- A6/A7) a `Settings ▸ panel` promise must be PROVEN (2026-12-05) --------
# The operator's rule: every value in a config file must be settable from the WebUI by
# hand. `DEDICATED` said `tools.yaml ▸ context` belonged to "Settings ▸ Harness" while
# the panel rendered NONE of its keys — the only way in was the raw YAML fallback, and
# this pin could not see it because it only checked the DECLARATION. So a panel claim is
# now a promise with an obligation: the schema carries a field under that prefix, or
# `settings.PANEL_PROOF` names the control (a literal that MUST exist in the WebUI).
_UI = _read_spa(REPO)
_unproven, _stale = [], []
_claims = [(f, p) for f, d in settings.DEDICATED.items() for p, v in d.items()
           if isinstance(v, str) and v.startswith("Settings ▸") and p != "*"]
for _f, _p in _claims:
    _backed = any(pp == _p or pp.startswith(_p + ".") for pp in _schema_paths(_f))
    _anchor = settings.PANEL_PROOF.get((_f, _p))
    if not _backed and not (_anchor and _anchor in _UI):
        _unproven.append("%s ▸ %s — claimed for a panel, rendered by no field and no proof"
                         % (_f, _p))
for (_f, _p), _anchor in settings.PANEL_PROOF.items():
    # A proof may belong to ANY DEDICATED prefix (a rail control is a surface too), but it
    # must belong to one that still exists and its anchor must still be in the WebUI.
    if _p not in (settings.DEDICATED.get(_f) or {}):
        _stale.append("%s ▸ %s — proof for a prefix that is no longer declared"
                      % (_f, _p))
    elif _anchor not in _UI:
        _stale.append("%s ▸ %s — anchor gone from the WebUI: %r" % (_f, _p, _anchor))
check("A6 every Settings-panel claim is backed by a field or a live control",
      not _unproven, _unproven)
check("A7 every proof anchor exists and its prefix is still declared (no dead proof)",
      not _stale, _stale)
check("A8 the context budgets the agent loop reads are settable from a panel",
      {"context.chat_tool_steps", "context.chat_tool_iters", "context.plan_first_steps",
       "context.plan_tool_steps", "context.chat_close_actions", "context.subagent_wait_secs",
       "context.fanout_max_steps", "context.open_todo_brief_limit",
       "context.tool_obs_limit", "context.render_max", "context.fs_read_max_bytes",
       # 2026-12-11: the off-load read-back window + the history-log cap are knobs too.
       "context.offload_window_min", "context.offload_window_max",
       "context.history_log_max"}
      <= _schema_paths("tools.yaml"))
_ids = {s["id"] for s in settings.sections()}
check("A3 the six structured sections exist",
      {"index", "compaction", "routing", "decisions",
       "hooks", "mcp_env"} <= _ids, sorted(_ids))
_compact_form = next((s for s in settings.sections() if s["id"] == "compaction"), {})
_compact_paths = {f["path"] for f in _compact_form.get("fields", [])}
check("A5 one Compaction form owns auto policy and summarizer settings",
      _compact_form.get("panel") == "compaction"
      and {"trigger_pct", "target_pct", "keep_recent",
           "summarizer.input_max_chars", "summarizer.output_max_chars",
           "summarizer.max_parts", "summarizer.instruction"} <= _compact_paths
      and "compaction.yaml" not in settings.DEDICATED,
      (_compact_form.get("panel"), sorted(_compact_paths),
       settings.DEDICATED.get("compaction.yaml")))
_compact_view = next((s for s in settings.view()["sections"]
                      if s.get("id") == "compaction"), {})
# 2026-12-30: the overlay path has ONE owner — the loader (`compaction_config.local_path()`),
# which also honours LONGRUN_CONFIG_OVERLAY_DIR. Comparing against a re-derived
# `settings.CONFIG_DIR/compaction.local.yaml` looked for a file the isolated battery
# never writes (it proved the wrong thing, not a regression).
from longrun.model import compaction_config as _cc  # noqa: E402
check("A6 the Compaction module exposes clickable editor paths for its files",
      "config/compaction.yaml" in (_compact_view.get("files") or [])
      and (("config/compaction.local.yaml" in (_compact_view.get("files") or []))
           == os.path.isfile(_cc.local_path()))
      and "config/compaction.yaml" in _read_spa(REPO)
      and 'data-config-file="' in _read_spa(REPO)
      and "openInEditor(link.dataset.configFile" in _read_spa(REPO),
      _compact_view.get("files"))
_routing_form = next((s for s in settings.sections() if s["id"] == "routing"), {})
check("A4 Models routing leaves subagent model and fallbacks to the Subagents panel",
      any(f["path"].startswith("roles.") for f in _routing_form.get("fields", []))
      and not any(f["path"] in ("roles.subagent.model", "roles.subagent.fallbacks")
                  for f in _routing_form.get("fields", []))
      and settings.DEDICATED.get("routing.yaml", {}).get("roles.subagent.model")
      == "Settings ▸ Subagents"
      and settings.DEDICATED.get("routing.yaml", {}).get("roles.subagent.fallbacks")
      == "Settings ▸ Subagents")

# ---- B) coercion rules ------------------------------------------------------
def _field(**kw):
    base = {"path": "x", "label": "x"}
    base.update(kw)
    return base


check("B1 an int respects its bounds",
      settings.coerce(_field(type="int", min=1, max=10), "7") == 7)
try:
    settings.coerce(_field(type="int", min=1, max=10), "99")
    bad = False
except ValueError:
    bad = True
check("B2 an out-of-range int is rejected", bad)
check("B3 a bool is a bool", settings.coerce(_field(type="bool"), True) is True)
check("B4 an enum accepts only its options",
      settings.coerce(_field(type="select", options=["a", "b"]), "b") == "b")
try:
    settings.coerce(_field(type="select", options=["a", "b"]), "c")
    bad = False
except ValueError:
    bad = True
check("B5 an unknown enum value is rejected", bad)
check("B6 a string list is trimmed, deduped and split on newlines/commas",
      settings.coerce(_field(type="strlist"), "*.log\n *.tmp,*.log\n") == ["*.log", "*.tmp"])
rows = settings.coerce(
    _field(type="rows", item=[_field(path="event", label="e", type="select",
                                     options=["Stop"]),
                              _field(path="timeout_secs", label="t", type="int",
                                     min=1, max=60)]),
    [{"event": "Stop", "timeout_secs": "5"}])
check("B7 rows coerce every sub-field",
      rows == [{"event": "Stop", "timeout_secs": 5}], rows)

# ---- C) update() validates and applies --------------------------------------
_orig_save = settings._save
captured = {}


def _fake_save(name, clean):
    captured["name"] = name
    captured["clean"] = clean
    return {}


try:
    settings._save = _fake_save
    bad = settings.update({"file": "index.yaml", "values": {"nope": 1}})
    check("C1 an unknown setting is refused", not bad.get("ok")
          and "unknown setting" in str(bad.get("error")), bad)
    bad = settings.update({"file": "index.yaml", "values": {"chunk_lines": 0}})
    check("C2 an out-of-range value is refused before writing", not bad.get("ok"))
    ok = settings.update({"file": "index.yaml",
                          "values": {"chunk_lines": 90, "ignore": ["*.log"]}})
    check("C3 a valid section is applied with typed values",
          ok.get("ok") and captured.get("name") == "index.yaml"
          and captured["clean"] == {"chunk_lines": 90, "ignore": ["*.log"]}, ok)
    bad = settings.update({"file": "providers.yaml", "values": {"x": 1}})
    check("C4 a file owned by a dedicated panel has no generic form",
          not bad.get("ok"), bad)
    bad = settings.update({"file": "index.yaml", "values": {}})
    check("C5 an empty payload is refused", not bad.get("ok"))
finally:
    settings._save = _orig_save
check("C6 dotted get/set create and read nested mappings",
      settings.get_path({"a": {"b": {"c": 3}}}, "a.b.c") == 3
      and (lambda d: (settings.set_path(d, "a.b.d", 4), settings.get_path(d, "a.b.d"))[1])({}) == 4)

# ---- D) API + WebUI wiring --------------------------------------------------
API = _read("src/longrun/core/api_v02.py")
UI = _read_spa(REPO)
check("D1 GET and POST /api/settings exist",
      'path == "/api/settings"' in API and API.count('"/api/settings"') >= 2)
check("D2 the panel renders schema-driven controls",
      "loadSettingsForms" in UI and "_setSectionEl" in UI and "_setReadField" in UI)
check("D3 every control type has a renderer",
      all(t in UI for t in ('"bool"', '"int"', '"select"', '"strlist"', '"rows"')))
check("D4 the per-tool advanced policy has object fields",
      "apOutside" in UI and "sbxPids" in UI and "data-adv" in UI
      and "_toolAdvanced" in UI)
check("D5 the approval policy POST accepts outside_workspace/timeout",
      "outside_workspace" in API and "timeout_secs" in API)
check("D6 the dedicated panels are listed, not duplicated",
      "setDedicated" in UI and bool(settings.DEDICATED))

# ---- E) the Config panel is a backup; every form lives in its own panel -----
_panels = {"harness", "hooks", "tools", "models", "subagents", "mcp", "knowledge",
           # 2026-12-12: the egress allowlist lives in Sandbox, the Telegram transport
           # knobs in Channels — both are real `data-cat` panels in index.html.
           "sandbox", "channels"}
_panels.add("compaction")
# 2026-12-16: "config" is a real home too — the Config panel (data-cat="config")
# carries the backup surfaces, among them the generic routing table.
_panels.add("config")
check("E1 every structured section declares a real home panel",
      all(s.get("panel") in _panels for s in settings.sections()),
      sorted({s.get("panel") for s in settings.sections()}))
check("E1a lifecycle hooks belong to the dedicated Hooks panel",
      any(s.get("file") == "hooks.yaml" and s.get("panel") == "hooks"
          for s in settings.sections()))
check("E2 view() exposes the panel for every section",
      all(sec.get("panel") for sec in settings.view()["sections"]))
check("E3 the WebUI routes each form to its declared panel",
      "_settingsSectionHost" in UI and "sec.panel" in UI)
check("E4 Settings ▸ Config keeps the raw-YAML fallback, stated plainly",
      # d7acd3275bf7 re-pin: the statement is the section tooltip now (the operator asked
      # for hover instead of a paragraph inside a card).
      'title="the complete fallback: every key is editable here"' in UI
      and "DO NOT REMOVE! ITS BACKUP (the complete fallback)" not in UI)
check("E5 the Context rail has no duplicate auto-compact controls",
      "cmpTrigger" not in UI and "cmpPolicyCard" not in UI
      and "loadCompactionPolicy" not in UI and "saveCompactionPolicy" not in UI
      and 'data-call="openSettings" data-args=\'["compaction"]\'' in UI)
check("E6 Info credits the maintainer's GitHub identity",
      # 6142e7117962: the handle IS the credit (operator: "togli mio nome, metti solo
      # @jagones84 come iperlink a github").
      ">@jagones84</a>" in UI and "Giovanni J. Agones" not in UI
      and "https://github.com/jagones84" in UI)

print("\n%d/%d checks passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
