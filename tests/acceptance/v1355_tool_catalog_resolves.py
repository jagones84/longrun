#!/usr/bin/env python3
"""v1355 — no tool the model is OFFERED is dead.

`registry.catalog()` is what the model is handed (its tool list). `tools._dispatch_execute`
resolves a name through a chain: `_DISPATCH` → namespace → gated (exclusive/delegation) →
promoted → discovered Matrix. A name in the catalog that resolves through NONE of them is a
tool the model can see and call and that answers `no implementation for tool '…'` (exit 127).

That class is real and was MEASURED: `registry.orphan_policies` (registry.py) records a
2026-11-14 incident — an enabled tool answered `unknown tool` while a Global rule told EVERY
session to call it, and the entry sat in the config looking like a live capability. Nothing
pinned the CATALOG side, so a tool added to a schema/discovery path but wired to no handler
would slip silently.

This mirrors the dispatch chain (resolution only — it never EXECUTES a tool).

Deterministic: no model, no network, no external MCP client.
Run: python3 tests/acceptance/v1355_tool_catalog_resolves.py
"""
import os
import shutil
import sys
import tempfile
import atexit

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix="sf-1355-")
atexit.register(lambda: shutil.rmtree(tmp, ignore_errors=True))
for k, d in (("LONGRUN_DATA_DIR", "data"), ("LONGRUN_CONFIG_DIR", "cfg"),
             ("LONGRUN_DB", "events.db"), ("LONGRUN_SESSIONS_DIR", "sessions")):
    os.environ[k] = os.path.join(tmp, d)
for d in ("data", "cfg", "sessions"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402
from longrun.tools import tools as T  # noqa: E402

# Deterministic: never start a configured external MCP client in a test.
registry._external_tools = lambda: {}

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def resolves(name, dispatch, tool_spec, mmap, pmap):
    """The execute path's resolution chain (tools._dispatch_execute), no execution."""
    if name in dispatch:
        return "dispatch"
    if "." in name and "__" not in name:
        ns = name.split(".", 1)[0]
        if ns in dispatch and ns != "fs":
            return "namespace"
    sch = ((tool_spec(name) or {}).get("schema") or {})
    if sch.get("_origin") in ("exclusive", "delegation"):
        return "gated"
    if name in pmap or (name + ".run") in pmap:
        return "promoted"
    if name in mmap or (name + ".run") in mmap:
        return "matrix"
    return None


from longrun.core import matrix as _mtx  # noqa: E402

_mmap = _mtx.discover_tools()
_pmap = _mtx.discover_promoted_tools()
_dispatch = T._DISPATCH

# ---- A. floors + anti-vacuity -------------------------------------------------
_native = [t.get("name") for t in registry.catalog()
           if t.get("name") and "__" not in str(t.get("name"))]
check("A1 the catalog offers a substantial native surface (>= 50)", len(_native) >= 50,
      "native=%d" % len(_native))
check("A2 anti-vacuity: a fabricated name resolves to nothing",
      resolves("zzz-not-a-tool", _dispatch, registry.tool_spec, _mmap, _pmap) is None)
check("A3 anti-vacuity: a real dispatch tool resolves via 'dispatch'",
      resolves("shell.exec", _dispatch, registry.tool_spec, _mmap, _pmap) == "dispatch")

# ---- B. the requirement -------------------------------------------------------
_dead = [n for n in _native if resolves(n, _dispatch, registry.tool_spec, _mmap, _pmap) is None]
check("B1 every OFFERED native tool resolves on the execute path",
      not _dead, "dead=%s" % _dead)

# ---- C. a description is what lets the model choose ---------------------------
_nodef = [t.get("name") for t in registry.catalog()
          if not str(t.get("description") or "").strip()]
check("C1 every catalogued tool carries a non-empty description",
      not _nodef, "no-description=%s" % _nodef[:8])

# ---- D. floor on the resolved set --------------------------------------------
_resolved = [n for n in _native if resolves(n, _dispatch, registry.tool_spec, _mmap, _pmap)]
check("D1 a healthy floor of the catalog resolves (>= 90%)",
      len(_resolved) >= int(0.9 * len(_native)), "%d/%d" % (len(_resolved), len(_native)))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
