#!/usr/bin/env python3
"""39d19cac6ff4 — every reachable tool is accepted by the name checks and decodes from its wire form

WHY: measured 2026-12-08 (A78) on 587bca7d. `registry.TOOL_SCHEMAS` is assembled at
IMPORT time from `_CANONICAL_SCHEMAS` + `LEGACY_SCHEMAS` alone; a PROMOTED tool
(`src/longrun/tools/promoted/*.py`) and a Matrix tool live in their OWN maps. The
prompt card was already fixed to read the catalogue row (09c06c601710), but THREE
residual readers still consulted the dict directly and therefore knew less than the
validator about a tool the registry does execute:

  * `agent._known_tool_name` (agent.py) — the bare-name markup dialect's admission
    check. It rejected 26 reachable tools, `grep.search` among them, so a bare
    `<tool_call>grep.search` bounced as "not a valid action" while `fs.read` was
    accepted.
  * `agent._decode_wire_tool` (agent.py) — the `ns__action` -> `ns.action` fallback.
    It failed for 25 of the 28 (every promoted tool but `grep.search`, whose wire
    entry the card builder had populated), so a model echoing the wire spelling it
    had just SEEN bounced.
  * `registry.tool_subject` (registry.py) — read `subject`/`_subtool` from the dict,
    so a promoted/Matrix tool resolved NO key and its policy regex was matched
    against the whole JSON args instead of the intended field.

The fix routes all three through ONE resolver, `registry.resolved_schema`, which is
the same provider chain `tool_spec` (and thus the validator) uses. This test pins the
INVARIANT for every reachable tool, not the three call sites: any future provider, or
any reader that bypasses the shared resolver, turns this red instead of silently
teaching a model that a real tool does not exist.

Deterministic: imports the registry + agent only. No server, model or network.
Run: python3 tests/acceptance/39d19cac6ff4_...py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry as R  # noqa: E402
from longrun.agent import agent as A  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    # `detail` explains a FAILURE; printing it beside a PASS reads as a contradiction
    # (A0's detail names the defect it rules out).
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- A. the seam itself ---------------------------------------------------
# The seam is read through `getattr` on purpose: on the pre-fix base it does not
# exist, and a pin that dies with AttributeError reports nothing about WHY. Every
# check below must FAIL legibly instead.
_resolve = getattr(R, "resolved_schema", None)
check("A0 `resolved_schema` is the one chain (public seam)",
      callable(_resolve),
      "registry.resolved_schema is missing — the readers still bypass the validator")


def _chain(name):
    """`(schema, prom, mtx, ext)` — or `(None, None, None, None)` when the seam is absent."""
    if not callable(_resolve):
        return (None, None, None, None)
    return _resolve(name, external=False)


check("A1 `external=False` keeps the MCP catalogue out of a name check",
      _chain("grep.search")[0] is not None,
      "a promoted tool resolves without spawning servers")

# A name NO provider knows stays unknown, so the check is not vacuous.
unknown = _chain("no.such.tool.a78")
check("A2 an unknown name resolves to None across the chain",
      unknown[0] is None and not any(unknown[1:]),
      str(unknown[0]))

# ---- B. every reachable non-static tool ----------------------------------
promoted = R._promoted_tools()
matrix = R._matrix_tools()
reachable = sorted(n for n in set(promoted) | set(matrix)
                   if "." in n or "__" in n)
check("B0 the reachable set is non-empty (the check is not vacuous)",
      len(reachable) >= 10, "%d tools" % len(reachable))
check("B1 grep.search is in the reachable set (the reported tool)",
      "grep.search" in reachable, str(reachable[:6]))

# B2: the bare-name admission check accepts every tool the registry EXECUTES.
rejected = [n for n in reachable if not A._known_tool_name(n)]
check("B2 _known_tool_name accepts every reachable tool",
      not rejected, str(rejected[:8]))

# B3: the wire spelling decodes. The wire map is populated by `openai_tools`, so
# clear it first — a COLD map is the worst case (a decode on a fresh process, or
# for a tool outside the native list).
saved = dict(R._TOOL_WIRE)
try:
    R._TOOL_WIRE.clear()
    undecoded = [n for n in reachable
                 if "__" not in n and A._decode_wire_tool(n.replace(".", "__")) != n]
finally:
    R._TOOL_WIRE.update(saved)
check("B3 _decode_wire_tool decodes every reachable tool with a COLD wire map",
      not undecoded, str(undecoded[:8]))

# B4: `tool_subject` reads the SAME schema the validator resolves. A tool that
# declares `subject` in the chain must yield that field as its subject.
subj_mismatch = []
for n in reachable:
    sch = _chain(n)[0] or {}
    key = sch.get("subject")
    if key:
        args = {key: "THE_SUBJECT"}
        if R.tool_subject(n, args) != "THE_SUBJECT":
            subj_mismatch.append((n, key, R.tool_subject(n, args)))
check("B4 tool_subject reads the chain's declared `subject` key",
      not subj_mismatch, str(subj_mismatch[:4]))

# A static tool keeps working — the fix must not regress the table it replaced.
check("B5 a static tool's subject still resolves (fs.read -> path)",
      R.tool_subject("fs.read", {"path": "/tmp/x"}) == "/tmp/x",
      R.tool_subject("fs.read", {"path": "/tmp/x"}))

# ---- C. the defect CLASS is still measurable ------------------------------
klass = sorted(n for n in reachable if R.TOOL_SCHEMAS.get(n) is None)
check("C1 the class this pins is non-empty (tools absent from TOOL_SCHEMAS)",
      len(klass) >= 20, "%d of %d reachable" % (len(klass), len(reachable)))
check("C2 every class member IS accepted (the defect this pin closes)",
      not [n for n in klass if not A._known_tool_name(n)],
      str([n for n in klass if not A._known_tool_name(n)][:8]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
