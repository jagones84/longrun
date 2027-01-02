#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (batch items decode the ns__action wire tool name like the single call lane) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""625e793e0794 — batch items decode the ns__action wire tool name like the single call lane

WHY: measured 2026-12-09 in session `architect`. The model emitted a batch of two
`job__dispatch` items; BOTH bounced as "batch item is not a valid tool call" and the
turn paid an extra model round (`agent.py` `_apply_chat_batch._one_tool` ->
`_chat_tool_call`). Root cause: `normalize_action` decodes the provider WIRE spelling
`ns__action` -> `ns.action` for the TOP-LEVEL call (`agent.py._decode_wire_tool`, the
2026-12-03 `evolve__create` fix), but a `batch` item NEVER reaches that normaliser — it
is handed straight to `_chat_tool_call`, whose name check only knew the dotted form. A
scan of the sessions found `job__dispatch`, `evolve__create`, `harness__status` and
`default.job__dispatch` rejected this way (10 items across 5 sessions).

Locked here: ONE spelling rule for both dialects. `_chat_tool_call` — the resolver BOTH
the single-call lane and the batch lane use — decodes `ns__action` before its name check,
exactly as the top-level path already does, and it NEVER invents a tool: a genuinely
unknown name still returns None, and an MCP `server__tool`/hallucinated name is left alone.

Deterministic: imports the registry + agent only. No server, model or network.
Run: python3 tests/acceptance/625e793e0794_batch_items_decode_the_ns_action_wire_tool_name_like_the_single_call_lane.py
"""
import inspect
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server as _srv   # noqa: E402,F401 — breaks the agent<->server import cycle
from longrun.agent import agent as A        # noqa: E402
from longrun.tools import registry as R     # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


_NAMES = set(R.tool_names())


class _Av02:
    """The minimal `api_v02` surface `_chat_tool_call` reads."""

    class registry:
        @staticmethod
        def tool_names():
            return _NAMES

    @staticmethod
    def normalize_tool_args(tool, args):
        return args


_AV = _Av02()


def _call(act):
    return A._chat_tool_call(act, _AV)


# ---- A. the measured offenders now resolve ----------------------------------
check("A1 the live `job__dispatch` batch item resolves",
      _call({"action": "tool", "tool": "job__dispatch", "args": {"job": "J151"}})
      == ("job.dispatch", {"job": "J151"}))
check("A2 `evolve__create` resolves",
      _call({"action": "tool", "tool": "evolve__create", "args": {"name": "x"}})
      == ("evolve.create", {"name": "x"}))
check("A3 `harness__status` resolves",
      _call({"action": "tool", "tool": "harness__status", "args": {}})
      == ("harness.status", {}))

# ---- B. the invariant: every catalogue tool decodes through the batch lane ---
def _simple(name):
    return "." in name and name.count(".") == 1


reachable = sorted(n for n in (set(R._promoted_tools()) | set(R._matrix_tools()))
                   if _simple(n))
check("B0 the reachable set is non-empty (the check is not vacuous)",
      len(reachable) >= 10, "%d tools" % len(reachable))
undecoded = [n for n in reachable
             if _call({"action": "tool", "tool": n.replace(".", "__"), "args": {}})
             != (n, {})]
check("B1 every reachable tool's wire form resolves in the batch lane",
      not undecoded, str(undecoded[:8]))

# ---- C. no over-reach: the fix never INVENTS a tool --------------------------
check("C1 an already-canonical name passes unchanged",
      _call({"action": "tool", "tool": "fs.read", "args": {"path": "a"}})
      == ("fs.read", {"path": "a"}))
check("C2 a canonical name in the ACTION slot still passes (the old dialect)",
      _call({"action": "fs.read", "args": {"path": "b"}}) == ("fs.read", {"path": "b"}))
check("C3 a genuinely unknown name is STILL rejected (returns None)",
      _call({"action": "tool", "tool": "no.such.tool.625e", "args": {}}) is None)
check("C4 a hallucinated `ns__action` whose dotted form is unknown is NOT invented",
      _call({"action": "tool", "tool": "frobnicate__widget", "args": {}}) is None)
check("C5 the decode leaves an unknown `ns__action` byte-identical",
      A._decode_wire_tool("frobnicate__widget") == "frobnicate__widget")
_mcp = sorted(n for n in _NAMES if "__" in n)
check("C6 a catalogue MCP `server__tool` name passes through unchanged",
      (not _mcp) or all(_call({"action": "tool", "tool": n, "args": {}}) == (n, {})
                        for n in _mcp), str(_mcp[:4]))

# ---- D. the top-level payload merge is untouched -----------------------------
check("D1 sibling keys (command/path/...) are still lifted into args",
      _call({"action": "tool", "tool": "shell.exec", "command": "ls"})
      == ("shell.exec", {"command": "ls"}))

# ---- E. wiring: the decode lives in the SHARED resolver ----------------------
_src = inspect.getsource(A._chat_tool_call)
check("E1 `_chat_tool_call` decodes the wire form itself (single source of truth)",
      "_decode_wire_tool(" in _src, "the batch lane would still bounce")
_agent_src = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
                  encoding="utf-8").read()
check("E2 the batch lane resolves items THROUGH `_chat_tool_call`",
      "tc = _chat_tool_call(it, av02)" in _agent_src)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
