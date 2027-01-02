#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (diagnostics must check the MCP, knowledge and sandbox subsystems.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""44c6a32e9fc4 — diagnostics must check the MCP, knowledge and sandbox subsystems.

The Settings ▸ Diagnostics panel (and the top-bar badge, `#settingsDiagBadge`)
RESERVED the panels `mcp`/`knowledge`/`sandbox` in `_issue`'s panel whitelist,
but no `collect()` check ever filled them: a broken MCP client, a knowledge index
whose embedding endpoint stopped (JAG-403), and an explicit sandbox backend the
host cannot provide (JAG-431r4b) all left ZERO findings. Three bounded,
read-only, never-raising checks now fill them.

Deterministic: no model, no network, no server — every subsystem reader is a
stub, so the assertions do not depend on the machine's real MCP/KB/sandbox state.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import diagnostics as diag  # noqa: E402
from longrun.interop import mcp_client  # noqa: E402
from longrun.memory import knowledge  # noqa: E402
from longrun.model import embed  # noqa: E402
from longrun.tools import sandbox  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _issues(fn, patches):
    """Call one check with module attributes stubbed; return the issue list."""
    undo = []
    for module, attr, value in patches:
        undo.append((module, attr, getattr(module, attr)))
        setattr(module, attr, value)
    try:
        return list(fn() or [])
    finally:
        for module, attr, old in reversed(undo):
            setattr(module, attr, old)


def _codes(fn, patches):
    return [i.get("code") for i in _issues(fn, patches)]


# ---- A) MCP: a configured-but-broken client is named --------------------------
_MCP = {"started": True, "clients": {
    "launch": {"enabled": True, "connected": False, "launcher_ok": False,
               "launcher": "npx", "tools": 0, "error": "command not found"},
    "down": {"enabled": True, "connected": False, "launcher_ok": True,
             "tools": 0, "error": "initialize failed"},
    "empty": {"enabled": True, "connected": True, "launcher_ok": True, "tools": 0},
    "off": {"enabled": False, "connected": False, "launcher_ok": True, "tools": 0},
}}
_mcp_issues = _issues(diag.mcp_issues, [(mcp_client, "status", lambda: _MCP)])
_mcp_codes = [i.get("code") for i in _mcp_issues]
check("A1 a launcher missing on this host -> mcp.launcher_missing",
      "mcp.launcher_missing" in _mcp_codes, _mcp_codes)
check("A2 an enabled client with no live session -> mcp.client_down",
      "mcp.client_down" in _mcp_codes, _mcp_codes)
check("A3 a connected client with zero tools -> mcp.zero_tools",
      "mcp.zero_tools" in _mcp_codes, _mcp_codes)
check("A4 a DISABLED client is ignored (exactly the 3 failing clients)",
      len(_mcp_issues) == 3, _mcp_codes)
check("A5 MCP not started -> silent (the subsystem is off, not broken)",
      _codes(diag.mcp_issues,
             [(mcp_client, "status", lambda: {"started": False, "clients": _MCP["clients"]})]) == [],
      "started:false")

# ---- B) Knowledge: only a MEANINGFUL embedding gap fires ----------------------
_KB = lambda chunks, embedded, model="openrouter:x/embed": {  # noqa: E731
    "exists": True, "chunks": chunks, "embedded": embedded, "embed_model": model}
check("B1 nothing embedded -> knowledge.embeddings_missing",
      _codes(diag.knowledge_issues, [(knowledge, "status", lambda: _KB(100, 0)),
                                     (embed, "last_error", lambda: "HTTP 429: rate limited")])
      == ["knowledge.embeddings_missing"])
check("B2 a 0.07% tail (2 of 2856) is NOT actionable",
      _codes(diag.knowledge_issues, [(knowledge, "status", lambda: _KB(2856, 2854))]) == [])
check("B3 a half-embedded index (50 of 100) IS actionable",
      _codes(diag.knowledge_issues, [(knowledge, "status", lambda: _KB(100, 50))])
      == ["knowledge.embeddings_missing"])
check("B4 lexical-only (no embedding model) stays silent",
      _codes(diag.knowledge_issues, [(knowledge, "status", lambda: _KB(100, 0, model=""))]) == [])
check("B5 no index -> no issues",
      _codes(diag.knowledge_issues,
             [(knowledge, "status", lambda: {"exists": False})]) == [])

# ---- C) Sandbox: an explicit backend the host cannot provide ------------------
check("C1 explicit backend unavailable -> sandbox.backend_unavailable",
      _codes(diag.sandbox_issues, [(sandbox, "_probe_cache", {
          "requested": "docker", "backend": "none",
          "available": {"docker": {"ok": False, "detail": "daemon unreachable"}}})])
      == ["sandbox.backend_unavailable"])
check("C2 an auto backend is never flagged",
      _codes(diag.sandbox_issues,
             [(sandbox, "_probe_cache", {"requested": "auto", "available": {}})]) == [])
check("C3 an available explicit backend is silent",
      _codes(diag.sandbox_issues, [(sandbox, "_probe_cache",
             {"requested": "bwrap", "available": {"bwrap": {"ok": True}}})]) == [])
check("C4 a COLD probe cache is silent (no probe is forced from diagnostics)",
      _codes(diag.sandbox_issues, [(sandbox, "_probe_cache", None)]) == [])

# ---- D) every check degrades to [] — it never raises --------------------------
def _boom(*_a, **_k):
    raise RuntimeError("boom")


for _fn, _patch in ((diag.mcp_issues, [(mcp_client, "status", _boom)]),
                    (diag.knowledge_issues, [(knowledge, "status", _boom)]),
                    (diag.sandbox_issues, [(sandbox, "_probe_cache", object())])):
    try:
        _ok = _codes(_fn, _patch) == []
    except Exception:  # noqa: BLE001 — a raise here is the defect under test
        _ok = False
    check("D %s never raises (degrades to [])" % _fn.__name__, _ok)

# ---- E) the new findings carry the reserved panel and a warning severity ------
check("E1 MCP issues carry panel=mcp",
      _mcp_issues and all(i.get("panel") == "mcp" for i in _mcp_issues),
      [i.get("panel") for i in _mcp_issues])
_kb_issue = _issues(diag.knowledge_issues, [(knowledge, "status", lambda: _KB(100, 0))])
check("E2 the knowledge issue carries panel=knowledge",
      _kb_issue and _kb_issue[0].get("panel") == "knowledge",
      _kb_issue[0].get("panel") if _kb_issue else None)
_sb_issue = _issues(diag.sandbox_issues, [(sandbox, "_probe_cache", {
    "requested": "docker", "available": {"docker": {"ok": False, "detail": "x"}}})])
check("E3 the sandbox issue carries panel=sandbox",
      _sb_issue and _sb_issue[0].get("panel") == "sandbox",
      _sb_issue[0].get("panel") if _sb_issue else None)
check("E4 all new findings are WARNINGS (actionable, never error)",
      all(i.get("severity") == "warning"
          for i in (_mcp_issues + _kb_issue + _sb_issue)),
      [i.get("severity") for i in (_mcp_issues + _kb_issue + _sb_issue)])

# ---- F) collect() actually runs them, and its shape is unchanged --------------
_src = open(os.path.join(REPO, "src", "longrun", "core", "diagnostics.py"),
            encoding="utf-8").read()
check("F1 collect() runs the three new checks",
      '("mcp", mcp_issues)' in _src and '("knowledge", knowledge_issues)' in _src
      and '("sandbox", sandbox_issues)' in _src)
_rep = diag.collect()
check("F2 collect() keeps {ok, summary, issues} with the actionable count",
      _rep.get("ok") and isinstance(_rep.get("summary"), dict)
      and {"errors", "warnings", "info", "actionable"} <= set(_rep["summary"])
      and isinstance(_rep.get("issues"), list),
      _rep.get("summary"))

print("---")
_okc = sum(results)
print("\n44c6a32e9fc4: %d/%d PASS" % (_okc, len(results)))
sys.exit(0 if _okc == len(results) else 1)
