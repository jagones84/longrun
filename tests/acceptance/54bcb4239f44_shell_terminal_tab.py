#!/usr/bin/env python3
"""54bcb4239f44 — the Terminal panel's "+": extra named shells, reachable by the agent.

Two halves, both asserted here:

1. the KEY FORMAT the WebUI's `termNew()` generates (`t_<sessionId>_<n>`) is the
   one `_shell` accepts — if either side drifts, the operator's tab becomes
   invisible to the agent and the guard refuses a legitimate call;
2. the GUARD: `shell{terminal:...}` accepts only this caller's OWN tab
   namespace. `/api/term/list` shows every live shell in the process, so an
   unguarded name would be a door into another session's shell. A refused name
   must be refused, not silently redirected.

Also pinned: passing `terminal` must NOT change the trust lookup. `sid` (the run
id) is what `_session_trust()` loads a record for; repurposing it as the shell
key would make a `locked` session fall back to `standard` and reach the HOST.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1602-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data",
    "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_DB": "events.db",
    "LONGRUN_SESSIONS_DIR": "sessions",
    "LONGRUN_GRAPH_DIR": "graphs",
    "LONGRUN_EDITS_DIR": "edits",
    "LONGRUN_RUNS_DIR": "runs",
    "LONGRUN_ROLES_DIR": "roles",
    "LONGRUN_COSTS_DIR": "costs",
    "LONGRUN_THREADS_DIR": "threads",
    "LONGRUN_PRICES_FILE": "prices.json",
    "LONGRUN_MATRIX_SRC": "matrix_src",
    "LONGRUN_MATRIX_DOT": "matrix_dot",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import tools as T          # noqa: E402
from longrun.tools import term as term_mod    # noqa: E402
from longrun.tools import registry            # noqa: E402

registry._external_tools = lambda: {}
registry._matrix_tools = lambda: {}
registry._promoted_tools = lambda: {}

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


SID = "sessV1602"
TAB1 = "t_%s_1" % SID
TAB2 = "t_%s_2" % SID
# The key the panel produces for ANOTHER session — this is what must stay out.
FOREIGN = "t_otherSession_1"

# --- 1. the schema advertises the argument -------------------------------
schema = (registry.TOOL_SCHEMAS.get("shell") or {}).get("properties") or {}
check("shell schema declares `terminal`", "terminal" in schema,
      sorted(schema))
canon = registry.canonical_schemas() if hasattr(registry, "canonical_schemas") else {}
if canonical := (canon.get("shell.exec") or {}).get("properties"):
    check("canonical shell.exec advertises `terminal`", "terminal" in canonical,
          sorted(canonical))

# --- 2. the KEY FORMAT the WebUI generates is the one the guard accepts ---
# Mirrors `_termTabKey(n)` in webui/index.html; the test is the handshake.
def webui_term_tab_key(session_id, n):
    return "t_" + str(session_id) + "_" + str(n)


check("WebUI key format is accepted by the guard",
      webui_term_tab_key(SID, 1) == TAB1 and TAB1.startswith("t_" + SID + "_"))
check("a foreign session's tab key is NOT in this namespace",
      not FOREIGN.startswith("t_" + SID + "_"))

# --- 3. a foreign terminal is refused, and the reason says why -----------
res = T._shell({"command": "echo hi", "terminal": FOREIGN}, SID)
check("foreign terminal refused", res.get("ok") is False, res)
check("refusal names the accepted namespace",
      "terminal" in str(res.get("error", ""))
      and "t_<session>_<n>" in str(res.get("error", "")),
      res.get("error"))

# A prefix that merely CONTAINS the session id is not enough (no substring match).
res = T._shell({"command": "echo hi", "terminal": "x_t_%s_1" % SID}, SID)
check("a name that only contains the session id is refused",
      res.get("ok") is False, res)

# --- 4. the session's own key never needs `terminal` ---------------------
check("the session's own shell is the default key",
      T._shell({"action": "read"}, SID).get("ok") is True)

# --- 5. the accepted tab is really used as the shell key -----------------
# Stubbed at the module seam `_shell_terminal`, so no shell is spawned and the
# assertion is about the KEY that reaches `term.get`, not about bash.
seen = {}


class _FakeShell:
    cwd = TMP
    kind = "bash"

    def run_capture(self, cmd, timeout=None, origin="agent", cwd=None, on_output=None):
        seen["cmd"] = cmd
        return {"ok": True, "exit_code": 0, "stdout": "hi\n"}


def _fake_terminal(key, cwd):
    seen["key"] = key
    return _FakeShell()


_real = T._shell_terminal
T._shell_terminal = _fake_terminal
try:
    res = T._shell({"command": "echo hi", "terminal": TAB2}, SID)
    check("accepted tab runs", res.get("ok") is True, res)
    check("the tab key (not the session id) is used as the shell key",
          seen.get("key") == TAB2, seen)

    seen.clear()
    res = T._shell({"command": "echo hi"}, SID)
    check("omitting `terminal` keeps the session's own shell",
          res.get("ok") is True and seen.get("key") == SID, seen)

    # --- 6. trust is resolved from the SESSION, never from the tab key ----
    # A locked session must stay locked even when it targets a tab: the trust
    # lookup receives `sid`, so `term.get` is never reached at all.
    seen.clear()
    _real_trust = T._session_trust
    T._session_trust = lambda _sid: "locked"
    try:
        res = T._shell({"command": "echo hi", "terminal": TAB1}, SID)
        check("a locked session stays locked on a tab", seen.get("key") is None,
              seen)
    finally:
        T._session_trust = _real_trust
finally:
    T._shell_terminal = _real

# --- 7. reset/read also honour the tab key -------------------------------
reset_seen = {}
_real_reset = term_mod.reset
term_mod.reset = lambda key: reset_seen.setdefault("key", key) or True
try:
    T._shell({"action": "reset", "terminal": TAB1}, SID)
    check("action=reset targets the tab key", reset_seen.get("key") == TAB1,
          reset_seen)
finally:
    term_mod.reset = _real_reset

print("\n%d/%d checks passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
