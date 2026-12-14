#!/usr/bin/env python3
"""31f2824683b8 — subagent role tool scope editable from the WebUI with a read-only preset and round-trip persistence.

WHY: the Trae-style conciseness lever is a HARD tool scope — a read-only
"search agent" that physically cannot write. The mechanism already existed
(`subagent.role_tools` + `registry.in_scope`, enforced on every delegation
path), but Settings ▸ Subagents could only SHOW a role's scope: no control could
set one (only the AI ✨ draft could), so the operator could not turn a role
read-only from the WebUI. This pin covers the closed gap:

  * `GET /api/subagents` exposes the canonical read-only surface
    (`read_only_tools`) — the SAME set a plan-locked session may call.
  * the panel edits the per-role `tools` list with a `read-only` / `full` preset,
    through the existing overlay writer, without touching the brief/trigger.
  * the value round-trips and is ENFORCED by `registry.in_scope`.
  * the shipped file stays the only default: no shipped role carries `tools`.

Run: python3 tests/acceptance/31f2824683b8_subagent_role_tool_scope_editable_from_the_webui_with_a_read_only_preset_and_round_trip_persistence.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-31f2824683b8-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR",
           "ROLES_DIR", "DATA_DIR", "COSTS_DIR", "THREADS_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_APPROVALS"] = os.path.join(TMP, "approvals.json")
os.environ["LONGRUN_PRICES_FILE"] = os.path.join(TMP, "prices.json")
os.environ["LONGRUN_AGENTS_FILE"] = os.path.join(TMP, "agents.json")
# The shipped file is the read-only BASE (never written); the operator delta lands
# in a temp overlay — exactly what the panel's writer does.
SHIPPED = os.path.join(REPO, "config", "subagents.yaml")
os.environ["LONGRUN_SUBAGENTS_CFG"] = SHIPPED
os.environ["LONGRUN_SUBAGENTS_OVERLAY"] = os.path.join(TMP, "subagents.overlay.yaml")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: F401,E402 — breaks the import cycle
from longrun.agent import subagent as SUB       # noqa: E402
from longrun.tools import registry              # noqa: E402

registry._external_tools = lambda: {}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read_spa(_root):
    """index.html plus the extracted assets as one source string (the SPA is disk-served)."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    for _rel in _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html):
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


# ------------------------------------------------ A. the canonical read-only surface --
_RO = registry.PLAN_READ_ONLY_TOOLS
check("A1 the canonical read-only surface is non-empty (SSOT = PLAN_READ_ONLY_TOOLS)",
      isinstance(_RO, (set, frozenset)) and len(_RO) > 0, len(_RO or ()))
check("A2 it admits the read + search tools a research child needs",
      all(registry.in_scope(t, list(_RO))
          for t in ("fs.read", "glob.list", "grep.search", "web.search", "web.fetch")),
      [t for t in ("fs.read", "glob.list", "grep.search", "web.search", "web.fetch")
       if not registry.in_scope(t, list(_RO))])
check("A3 it denies the WRITE surface (that is what makes it read-only)",
      not any(registry.in_scope(t, list(_RO))
              for t in ("fs.write", "fs.edit", "shell", "shell.exec", "git", "python")),
      [t for t in ("fs.write", "fs.edit", "shell", "git", "python")
       if registry.in_scope(t, list(_RO))])

# ------------------------------------------------ B. round-trip via the panel's writer --
_cfg = SUB.load_cfg(reload=True)
_orig_roles = dict(_cfg.get("roles") or {})
try:
    _scoped = dict(_orig_roles)
    _scoped["researcher"] = dict(_orig_roles.get("researcher") or {})
    _scoped["researcher"]["tools"] = sorted(_RO)
    _cfg["roles"] = _scoped
    SUB.save_cfg(_cfg)
    SUB.load_cfg(reload=True)
    check("B1 a scope saved through the panel's writer round-trips (role_tools returns it)",
          SUB.role_tools("researcher") == sorted(_RO), SUB.role_tools("researcher")[:4])

    # the brief editor's own merge: change the brief, keep the scope
    _merged = SUB.merge_roles(SUB.load_cfg(reload=True).get("roles") or {},
                              {"researcher": "new brief text"})
    check("B2 editing a role's brief keeps its tools scope (the merge, not a flatten)",
          _merged["researcher"].get("tools") == sorted(_RO)
          and _merged["researcher"].get("brief") == "new brief text", _merged["researcher"])

    # clearing the scope (the `full` preset) makes the role unrestricted again
    _cleared = dict(SUB.load_cfg(reload=True).get("roles") or {})
    _cleared["researcher"] = {"brief": "b"}
    _cfg2 = dict(SUB.load_cfg(reload=True))
    _cfg2["roles"] = _cleared
    SUB.save_cfg(_cfg2)
    SUB.load_cfg(reload=True)
    check("B3 clearing the scope (the `full` preset) makes the role unrestricted",
          SUB.role_tools("researcher") is None, SUB.role_tools("researcher"))
finally:
    # never leave a scope behind: restore the shipped roles through the same writer
    _base = SUB.load_cfg(reload=True)
    _base["roles"] = _orig_roles
    _has_tools = any(isinstance(v, dict) and "tools" in v for v in _orig_roles.values())
    if not _has_tools:
        # ensure the overlay is emptied, not left as a delta of the defaults
        try:
            if os.path.isfile(os.environ["LONGRUN_SUBAGENTS_OVERLAY"]):
                os.unlink(os.environ["LONGRUN_SUBAGENTS_OVERLAY"])
        except OSError:
            pass
    SUB.load_cfg(reload=True)

# ------------------------------------------------ C. the scope is enforced on the child --
_scope = sorted(_RO)
check("C1 a read-only scope admits a read tool on the delegated run",
      registry.in_scope("fs.read", _scope))
check("C2 the SAME scope refuses a write tool (the search agent cannot write)",
      not registry.in_scope("fs.write", _scope))
_d, _why = registry.classify("fs.write", {"path": "x"}, None, None,
                             allow=_scope, scope_name="researcher")
check("C3 the refusal is a role_scope deny, before every other gate",
      _d == "denied" and "role_scope:researcher" in _why, (_d, _why))

# ------------------------------------------------ D. the WebUI wiring (source) --
_ui = _read_spa(REPO)
check("D1 the panel reads the canonical preset from read_only_tools",
      "read_only_tools" in _ui and "_subReadOnly" in _ui)
check("D2 each role card owns an editable tool-scope field",
      'aria-label", "tool scope for role "' in _ui
      and "tool scope — exact names or namespaces" in _ui)
check("D3 the read-only / full presets exist",
      'textContent = "read-only"' in _ui and 'textContent = "full"' in _ui)
check("D4 writing the scope sets base.tools and never touches the brief",
      "_writeScope" in _ui and "base.tools = clean" in _ui and "delete base.tools" in _ui
      and "Object.assign({}, cur, { brief: ta.value })" in _ui)

# ------------------------------------------------ E. the API wiring (source) --
with open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
          encoding="utf-8") as _f:
    _api = _f.read()
check("E1 GET /api/subagents exposes the canonical read-only surface",
      '"read_only_tools": sorted(_reg.PLAN_READ_ONLY_TOOLS)' in _api)

# ------------------------------------------------ F. SSOT: nothing narrowed by default --
try:
    import yaml
    with open(SHIPPED, encoding="utf-8") as _f:
        _shipped = yaml.safe_load(_f.read()) or {}
except Exception as _e:  # noqa: BLE001
    _shipped = {"roles": {}}
    print("note: shipped yaml unreadable (%s)" % _e)
_sroles = _shipped.get("roles") or {}
check("F1 no shipped role carries `tools` (default stays unrestricted, per 2026-12-10)",
      all(not (isinstance(v, dict) and "tools" in v) for v in _sroles.values()),
      {k: v for k, v in _sroles.items() if isinstance(v, dict) and "tools" in v})
_drift = [n for n in _sroles
          if "tools" in ((SUB.DEFAULT_CFG.get("roles") or {}).get(n) or {})]
check("F2 the DEFAULT_CFG fallback carries no tools key either (shape parity)",
      not _drift, _drift)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
