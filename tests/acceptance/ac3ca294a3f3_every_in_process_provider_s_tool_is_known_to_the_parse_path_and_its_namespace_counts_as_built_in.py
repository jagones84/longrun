#!/usr/bin/env python3
"""ac3ca294a3f3 — every in-process provider's tool is KNOWN to every reader.

Live defect (2026-12-08, same root cause as 09c06c601710): `registry.TOOL_SCHEMAS`
is assembled at import time from `_CANONICAL_SCHEMAS` + `LEGACY_SCHEMAS`, so the 28
PROMOTED tools (`src/longrun/tools/promoted/*.py` — `grep.search`, `graph.*`,
`sysprobe.*`, `skilltemp.*`, `ruleaudit.*`, `cost.status`, `chatroom.broadcast`,
`diskrot.*`, `test.*`, `toolcontract.audit`) are ABSENT from it while `catalog()`,
the prompt card and the validator all resolve them.

Two readers still asked the truncated dict and therefore disagreed with the rest of
the harness:

  * `agent._known_tool_name` (agent.py:1137) refused all 28 in the bare-name text
    dialect, so a model echoing `<tool_call>grep.search…` was told the tool did not
    exist; `agent._decode_wire_tool` never decoded `grep__search` back either.
  * `KNOWN_NAMESPACES` (registry.py) carried 39 of 49 namespaces, and
    `core.matrix._builtin_tool_names` uses it to REFUSE a Matrix tool that collides
    with a built-in — a guard hole for 10 namespaces.

The fix resolves through ONE seam (`registry.local_schema` / `known_tool_name`),
which unions the three IN-PROCESS providers and never starts an MCP client.

This test pins the INVARIANT, not the tool list: whatever a Nucleous provider serves
must be known to the parse path and its namespace must count as built-in. A new
promoted module, a new provider, or a reader that goes back to `TOOL_SCHEMAS` turns
this red instead of silently bouncing real tools.

Deterministic: imports the registry only. No server, model or network.
Run: python3 tests/acceptance/ac3ca294a3f3_...py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


from longrun.tools import registry as R          # noqa: E402
from longrun.agent import agent as A            # noqa: E402
from longrun.core import matrix as M            # noqa: E402


# ---- A. the reported tool, in every dialect the model can reach -----------
check("A1 grep.search is a tool the catalogue serves",
      any(t["name"] == "grep.search" for t in R.catalog()))

check("A2 the PARSE path accepts grep.search by name",
      A._known_tool_name("grep.search") is True)

check("A3 the wire spelling decodes back to the canonical name",
      A._decode_wire_tool("grep__search") == "grep.search",
      A._decode_wire_tool("grep__search"))

# `getattr` on purpose: on the BASE commit the shared resolver does not exist yet,
# and an AttributeError here would abort the run with a traceback — a crash reads as
# "broken test", not as "the invariant is violated". A missing resolver must be a
# plain FAIL so the base result names every violation in one go.
_resolver = getattr(R, "local_schema", None)
_required = list((_resolver("grep.search").get("required") if _resolver else []) or [])
check("A4 its schema resolves without an entry in TOOL_SCHEMAS",
      R.TOOL_SCHEMAS.get("grep.search") is None and _required == ["pattern"],
      "TOOL_SCHEMAS=%r required=%r" % (R.TOOL_SCHEMAS.get("grep.search"), _required))


# ---- B. the invariant: EVERY in-process provider's tool is known -----------
provided = sorted({n for n in (set(R.TOOL_SCHEMAS) | set(R.LEGACY_SCHEMAS)
                               | set(R.promoted_tools()) | set(R._matrix_tools()))
                   if "__" not in n})
unknown = [n for n in provided if not A._known_tool_name(n)]
check("B1 every tool a Nucleous provider serves is known to the parse path",
      not unknown, str(unknown[:8]))
check("B2 the invariant is not vacuous (the provider union is populated)",
      len(provided) >= 200, "%d tools" % len(provided))

# The 28 promoted tools are exactly the class this defect hit; pin the count so a
# promoted module that stops resolving is caught even if it also leaves the union.
promoted_only = sorted(set(R.promoted_tools()) - set(R.TOOL_SCHEMAS))
check("B3 the promoted class is non-empty and fully known",
      len(promoted_only) >= 28 and not [n for n in promoted_only
                                        if not A._known_tool_name(n)],
      "%d promoted, %d unknown" % (len(promoted_only),
                                   len([n for n in promoted_only
                                        if not A._known_tool_name(n)])))

# ---- C. the namespace set covers every provider's namespace ---------------
served_ns = {n.split(".", 1)[0] for n in provided if "." in n}
missing_ns = sorted(served_ns - set(R.KNOWN_NAMESPACES))
check("C1 KNOWN_NAMESPACES covers every namespace a provider serves",
      not missing_ns, str(missing_ns))
check("C2 the Matrix collision guard sees the promoted namespaces",
      {"grep", "graph", "sysprobe", "skilltemp"} <= M._builtin_tool_names(),
      str(sorted({"grep", "graph", "sysprobe", "skilltemp"}
                 - M._builtin_tool_names())))

# ---- D. the guards the fix must NOT break --------------------------------
check("D1 an external MCP name is NOT decoded into an invented dotted tool",
      A._decode_wire_tool("chrome-devtools__click") == "chrome-devtools__click")
check("D2 a fabricated name is still refused (a stray word never executes)",
      A._known_tool_name("nope.nope") is False
      and A._known_tool_name("") is False)

# ---- E. the CARD carries what the VALIDATOR enforces ---------------------
# The reported symptom was an EMPTY prompt card: `pattern` was required by the
# validator while the envelope the model received had no properties at all. The
# card is one resolver away from the validator now (openai_tools reads the
# catalogue row); pin the equality for the reported tool and for the whole
# promoted class so a reader that goes back to `TOOL_SCHEMAS` is caught here.
def _card(name):
    for c in R.openai_tools(names=[name]):
        fn = c.get("function") or {}
        if fn.get("name") in (R._wire_tool_name(name), name):
            return fn
    return {}


def _validator(name):
    return ((R.tool_spec(name) or {}).get("schema") or {})


_grep_card = _card("grep.search")
_grep_params = _grep_card.get("parameters") or {}
check("E1 the grep.search CARD ships the validator's properties",
      set(_grep_params.get("properties") or {})
      == set(_validator("grep.search").get("properties") or {}),
      "%s vs %s" % (sorted(_grep_params.get("properties") or {}),
                    sorted(_validator("grep.search").get("properties") or {})))
check("E2 the grep.search CARD tells the model `pattern` is REQUIRED",
      list(_grep_params.get("required") or []) == ["pattern"],
      str(_grep_params.get("required")))
check("E3 the grep.search CARD carries real description text, not the bare name",
      len(str(_grep_card.get("description") or "")) > 20,
      "%d chars" % len(str(_grep_card.get("description") or "")))

# The class, not the instance: every promoted tool's card must agree with its
# validator schema (properties + required). Empty `properties` is only legitimate
# when the validator has none either.
_card_divergence = []
for _n in sorted(R.promoted_tools()):
    _cp = (_card(_n).get("parameters") or {})
    _vs = _validator(_n)
    if (set(_cp.get("properties") or {}) != set(_vs.get("properties") or {})
            or list(_cp.get("required") or []) != list(_vs.get("required") or [])):
        _card_divergence.append(_n)
check("E4 every promoted tool's CARD matches its validator schema",
      not _card_divergence, str(_card_divergence[:8]))

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
