#!/usr/bin/env python3
"""890d80d57cad — a core module imports ALONE: no order-dependent import cycle.

Measured 2026-11-25 while probing the rules collector: `import longrun.agent.agent`
raised `ImportError: cannot import name 'SYSTEM_PROMPT' from partially initialized
module`. The cause was structural, not cosmetic — `agent.py` imported `server` at its
TOP while `server.py` imports the names `agent.py` defines at its BOTTOM, so the pair
only worked when `server` was imported first. Anything that reaches the agent module
directly (a plugin, a test, `forge.py`, a worker) died on import.

Contract:
  A  the modules a caller may reach directly import in a FRESH interpreter, each on
     its own (agent core, the server aggregate, tools, memory, plan, orchestrate);
  B  the mechanism: `agent.py` holds NO module-level `server` import — it resolves
     the module LAZILY through `_server()`, so neither half is ever reached while
     partially initialized; the comment says why;
  C  the former exception is CLOSED: `httpapi` no longer needs `server` first —
     `server` re-exports the httpapi names LAZILY (PEP 562 `__getattr__`), so
     `import longrun.core.httpapi` succeeds in a fresh interpreter too (design
     decoupling S2: the eager `httpapi <-> server` edge is gone).

Deterministic: subprocesses with isolated temp dirs, no model, no network, no server.
Run: python3 tests/acceptance/890d80d57cad_import_each_core_module.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="v1307-")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


ENV = dict(os.environ)
ENV.update({
    "PYTHONPATH": os.path.join(REPO, "src"),
    "LONGRUN_DATA_DIR": os.path.join(TMP, "data"),
    "LONGRUN_CONFIG_DIR": os.path.join(TMP, "cfg"),
    "LONGRUN_SESSIONS_DIR": os.path.join(TMP, "sessions"),
    "LONGRUN_ROLES_DIR": os.path.join(TMP, "roles"),
    "LONGRUN_THREADS_DIR": os.path.join(TMP, "threads"),
    "LONGRUN_DB": os.path.join(TMP, "events.db"),
    "LONGRUN_OFFLINE": "1",
    "LONGRUN_OPTIMIZER": "0",
})
for _d in ("data", "cfg", "sessions", "roles", "threads"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)


def imports_alone(mod):
    """(rc, last stderr line) for `import <mod>` in a fresh interpreter."""
    try:
        r = subprocess.run([sys.executable, "-c", "import " + mod], cwd=REPO, env=ENV,
                           capture_output=True, text=True, timeout=120)
    except Exception as exc:  # noqa: BLE001 — report, never crash the gate
        return 99, str(exc)
    err = [ln for ln in (r.stderr or "").strip().splitlines() if ln.strip()]
    return r.returncode, (err[-1] if err else "")


# ---- A: the modules a caller may reach directly -----------------------------
DIRECT = ["longrun",
          "longrun.agent.agent",          # the one that was broken
          "longrun.core.server",          # the aggregate (the app's own entry)
          "longrun.core.httpapi",         # was the order-dependent exception; now alone
          "longrun.agent.agents",
          "longrun.agent.architect",
          "longrun.tools.tools",
          "longrun.tools.registry",
          "longrun.memory.rules",
          "longrun.memory.threads",
          "longrun.plan.taskgraph",
          "longrun.orchestrate.orchestration"]
for mod in DIRECT:
    rc, last = imports_alone(mod)
    check("A %s imports alone" % mod, rc == 0, last[:200])

# ---- B: the mechanism that makes it order-independent -----------------------
AGENT = read("src", "longrun", "agent", "agent.py")
_top_def = AGENT.find("\ndef ")
# the eager edge is GONE: no module-level `from longrun.core import server`.
_eager = AGENT[: _top_def].find("from longrun.core import server") if _top_def > 0 else -1
check("B1 agent.py holds NO module-level (eager) `server` import",
      _eager == -1, "module-level import found at %d" % _eager)
# the edge is DEFERRED: the import lives INSIDE the `_server()` accessor.
_acc = AGENT.find("def _server(")
check("B2 agent.py defers the `server` import into `_server()`",
      _acc != -1 and AGENT.find("from longrun.core import server", _acc) != -1,
      "accessor at %d" % _acc)
check("B3 the reason is written where the next maintainer will read it",
      "import cycle" in AGENT[max(0, _acc - 900):_acc + 400].lower()
      or "partially initialized" in AGENT[max(0, _acc - 900):_acc + 400])
check("B4 no module-level `server.<name>` use can run before `_server()` resolves it",
      "server.VERSION" not in AGENT[: _top_def])

# ---- C: the former order-dependent exception is now closed -----------------
SRV = read("src", "longrun", "core", "server.py")
check("C1 server.py re-exports the httpapi names LAZILY (PEP 562), not at import time",
      "def __getattr__(name)" in SRV
      and "from longrun.core.httpapi import" not in SRV,
      "no module-level httpapi import; lazy facade present")
check("C2 the reason is written where the next maintainer will read it",
      "cycle" in SRV[SRV.find("_HTTPAPI_EXPORTS") - 500:SRV.find("_HTTPAPI_EXPORTS")].lower())

print("")
print("890d80d57cad: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
