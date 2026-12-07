#!/usr/bin/env python3
"""c28bc6cd5294 — a Settings save is LIVE on the next turn (hot reload, no restart).

WHY: the operator added a provider in Settings ▸ Models and it was not active, and
the Turn-budgets / Prompt-caps cards even documented "applies after a restart".
Measured in the tree:
  * `agent.py` (and `prompt.py`, `rules.py`, `term.py`, `sandbox.py`, `acceptance.py`)
    bind a context limit once at import, so a card save stayed stale until restart;
  * `providers.upsert_provider` cleared only the merged-file cache — the 30 s TCP
    reachability verdicts and the 600 s local-roster cache still served the OLD
    provider, so a saved provider was not "active" at once;
  * the config file watcher published a UI event but never re-read the owning
    module, so a change made outside the API was announced, not applied.

This test locks the fix:
  A  `context_limits.refresh()` re-binds the import-time caps (agent, rules, term,
     sandbox) and the `core/server` facade — the NEXT turn sees the new value.
  B  every provider mutation drops `_cache`, `_REACH` and `_LOCAL_CTX`, so a saved
     provider resolves and appears in the catalogue immediately (no restart, no
     stale probe).
  C  ONE post-write hook (`configfiles.refresh`) is called by a Settings save, by
     the raw editor and by the file watcher; a tools.yaml write refreshes both the
     registry and the import-time caps.
  D  the cards no longer claim a restart is required.

Run: python3 tests/acceptance/c28bc6cd5294_a_settings_save_is_live_on_the_next_turn_hot_reload_of_every_section_and_provider.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-hotreload-")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.environ["LONGRUN_PROVIDERS_LOCAL"] = os.path.join(TMP, "providers.local.yaml")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import context_limits as CL  # noqa: E402
from longrun.model import providers as P  # noqa: E402
from longrun.agent import agent as A  # noqa: E402
from longrun.core import server as SERVER  # noqa: E402
from longrun.memory import rules as RULES  # noqa: E402
from longrun.tools import term as TERM  # noqa: E402
from longrun.tools import sandbox as SANDBOX  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _src(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


# ── A · the import-time caps are re-bound by refresh() ─────────────────────
before = (A.CHAT_TOOL_MAX_STEPS, SERVER.CHAT_TOOL_MAX_STEPS,
          RULES.MAX_BYTES, TERM.CAPTURE_MAX, SANDBOX.MAX_OUTPUT_BYTES)
OVERRIDES = {
    "LONGRUN_CHAT_TOOL_STEPS": "77",     # agent.py + the server facade
    "LONGRUN_RULES_MAX": "4242",         # memory/rules.py
    "LONGRUN_SHELL_CAPTURE_MAX": "9000",  # tools/term.py
    "LONGRUN_SANDBOX_MAX_OUTPUT": "123456",  # tools/sandbox.py
}
try:
    for key, val in OVERRIDES.items():
        os.environ[key] = val
    updated = CL.refresh()
    after = (A.CHAT_TOOL_MAX_STEPS, SERVER.CHAT_TOOL_MAX_STEPS,
             RULES.MAX_BYTES, TERM.CAPTURE_MAX, SANDBOX.MAX_OUTPUT_BYTES)
    check("refresh re-binds the agent turn budget", A.CHAT_TOOL_MAX_STEPS == 77,
          (before[0], A.CHAT_TOOL_MAX_STEPS))
    check("refresh re-binds the server facade too (no stale re-export)",
          SERVER.CHAT_TOOL_MAX_STEPS == 77, SERVER.CHAT_TOOL_MAX_STEPS)
    check("refresh re-binds the rules / terminal / sandbox caps",
          (RULES.MAX_BYTES, TERM.CAPTURE_MAX, SANDBOX.MAX_OUTPUT_BYTES) == (4242, 9000, 123456),
          after)
    check("refresh reports the bindings it updated",
          "longrun.agent.agent.CHAT_TOOL_MAX_STEPS" in updated
          and "longrun.core.server.CHAT_TOOL_MAX_STEPS" in updated, updated)
finally:
    for key in OVERRIDES:
        os.environ.pop(key, None)
    CL.refresh()
check("reverting the config restores the previous bindings",
      (A.CHAT_TOOL_MAX_STEPS, SERVER.CHAT_TOOL_MAX_STEPS,
       RULES.MAX_BYTES, TERM.CAPTURE_MAX, SANDBOX.MAX_OUTPUT_BYTES) == before)


# ── B · a saved provider is active at once (every derived cache dropped) ───
def _seed():
    """Fill the caches a previous read would have left behind."""
    with P._REACH_LOCK:
        P._REACH[("example.com", 443)] = (float("inf"), False)
    with P._LOCAL_CTX_LOCK:
        P._LOCAL_CTX["acme"] = {"stale-model": 4096}
        P._LOCAL_CTX_TS["acme"] = 1.0


def _clean():
    return len(P._REACH) == 0 and len(P._LOCAL_CTX) == 0 and len(P._LOCAL_CTX_TS) == 0


os.environ["ACME_KEY"] = "test-key"
_seed()
saved = P.upsert_provider({
    "id": "acme", "kind": "openai", "base_url": "https://api.acme.test/v1",
    "api_key_env": "ACME_KEY", "models": [{"id": "acme-1", "context_length": 8192}],
})
check("save provider drops the reachability and local-roster caches",
      saved.get("ok") is True and _clean(), (saved, len(P._REACH), len(P._LOCAL_CTX)))
check("a saved provider resolves on the next read, with no reload call",
      P.resolve("acme:acme-1") is not None
      and any(p.get("id") == "acme" for p in P.providers()))
check("its endpoint is already the saved one",
      (P.endpoint("acme:acme-1") or [None])[0] == "https://api.acme.test/v1/chat/completions",
      P.endpoint("acme:acme-1"))
check("a cloud provider with its key is available at once",
      P.available(P.get("acme")) is True)

_seed()
P.add_model("acme", "acme-2", 16384)
check("add model drops the derived caches and resolves immediately",
      _clean() and P.resolve("acme:acme-2") is not None)
_seed()
P.set_default("acme:acme-1")
check("set default drops the derived caches and is live",
      _clean() and P.load().get("default") == "acme:acme-1")
_seed()
P.remove_model("acme", "acme-2")
check("remove model drops the derived caches", _clean())
_seed()
P.remove_provider("acme")
check("remove provider drops the derived caches and the provider is gone",
      _clean() and not any(p.get("id") == "acme" for p in P.providers()))
_seed()
P.reload()
check("reload clears the same caches", _clean())
os.environ.pop("ACME_KEY", None)


# ── C · ONE post-write hook is reached by every writer ─────────────────────
from longrun.core import settings as SETTINGS  # noqa: E402
from longrun.tools import registry  # noqa: E402

shipped_steps = A.CHAT_TOOL_MAX_STEPS
saved = SETTINGS.update({"file": "tools.yaml",
                         "values": {"context.chat_tool_steps": 41}})
check("a real Settings save is accepted", saved.get("ok") is True, saved.get("error"))
check("the saved cap is LIVE on the next turn (no restart)",
      A.CHAT_TOOL_MAX_STEPS == 41, A.CHAT_TOOL_MAX_STEPS)
check("the saved cap was PERSISTED, not only kept in memory",
      (registry.load_config(reload=True).get("context") or {}).get("chat_tool_steps") == 41,
      registry.load_config())
# Put the shipped value back so this test leaves no residue in the overlay.
SETTINGS.update({"file": "tools.yaml",
                 "values": {"context.chat_tool_steps": shipped_steps}})
check("reverting the cap is live again",
      A.CHAT_TOOL_MAX_STEPS == shipped_steps
      and (registry.load_config(reload=True).get("context") or {}).get("chat_tool_steps")
      == shipped_steps)

SET = _src("src/longrun/core/settings.py")
CFG = _src("src/longrun/core/configfiles.py")
EVT = _src("src/longrun/core/events.py")
check("a Settings save calls the post-write hook",
      "_configfiles.refresh(name)" in SET)
check("the hook re-reads tools.yaml AND the import-time caps",
      "def refresh(name)" in CFG and "context_limits.refresh" in CFG)
check("the raw editor reuses the same hook", '"reloaded": refresh(name)' in CFG)
check("the config watcher applies an out-of-band edit, not only announces it",
      "configfiles.refresh(os.path.basename(p))" in EVT)
from longrun.core import configfiles  # noqa: E402
check("a tools.yaml write refreshes the registry and the caps",
      {"tools", "limits"} <= set(configfiles.refresh("tools.yaml")),
      configfiles.refresh("tools.yaml"))


# ── D · the cards no longer promise a restart ──────────────────────────────
check("Turn budgets says the save applies to the next turn",
      "no restart is needed" in SET and "applies after a restart" not in SET)
check("Prompt caps no longer says 'Bound at service start'",
      "Bound at service start" not in SET)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
