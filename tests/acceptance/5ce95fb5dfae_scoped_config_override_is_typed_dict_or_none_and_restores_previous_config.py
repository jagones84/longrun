#!/usr/bin/env python3
"""5ce95fb5dfae — scoped_config override is typed dict or None and restores previous config

WHY: Serena/Pyright reported `scoped_config` (registry.py:56):
`Argument of type "dict | None" cannot be assigned to parameter "value" of type
"None"` because `_CFG_OVERRIDE` was inferred as `ContextVar[None]` from
`default=None`. The fix annotates it `ContextVar[dict | None]`. This pin proves
the runtime contract the annotation describes: a dict cfg is visible inside the
block (deep-copied), a non-dict cfg clears the override, and exit restores the
previous value.

Run: python3 tests/acceptance/5ce95fb5dfae_scoped_config_override_is_typed_dict_or_none_and_restores_previous_config.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-5ce95fb5dfae-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# A: the ContextVar default is None and accepts a dict (the typed contract)
check("A1 default override is None", registry._CFG_OVERRIDE.get() is None)

# B: a dict cfg is visible inside the block and is a deep copy
candidate = {"tools": {"demo.tool": {"enabled": True}}}
with registry.scoped_config(candidate):
    seen = registry._CFG_OVERRIDE.get()
    check("B1 dict cfg visible inside scoped_config", seen == candidate, seen)
    check("B2 override is a copy, not the caller's object", seen is not candidate)
    candidate["tools"]["demo.tool"]["enabled"] = False
    check("B3 caller mutation does not leak into the override",
          seen["tools"]["demo.tool"]["enabled"] is True, seen)
check("B4 override restored to None after exit", registry._CFG_OVERRIDE.get() is None)

# C: a non-dict cfg clears the override (existing behaviour, unchanged)
with registry.scoped_config({"tools": {}}):
    with registry.scoped_config(None):
        check("C1 non-dict cfg clears the override",
              registry._CFG_OVERRIDE.get() is None)
    check("C2 nested exit restores the outer override",
          registry._CFG_OVERRIDE.get() == {"tools": {}},
          registry._CFG_OVERRIDE.get())
check("C3 override restored to None after outer exit",
      registry._CFG_OVERRIDE.get() is None)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
