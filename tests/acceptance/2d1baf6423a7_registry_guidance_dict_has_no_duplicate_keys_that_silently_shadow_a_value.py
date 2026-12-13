#!/usr/bin/env python3
"""2d1baf6423a7 — registry guidance dict has no duplicate keys that silently shadow a value

WHY: `_SUBTOOL_GUIDANCE` (the per-subtool line the model reads in the tool
discovery index) declared `sessions.goal` and `sessions.stop` TWICE in one dict
literal: a rich multi-line form AND a one-line form (both added in the same
commit `d87f3c6ff`). Python keeps the LAST key, so the richer earlier value was
dead and a future edit to it would silently do nothing — a classic "changed but
nothing happened" trap measured in this repo before.

The contract pinned here:
  A `_SUBTOOL_GUIDANCE` resolves `sessions.goal` / `sessions.stop` to ONE,
    non-empty line each (the effective value the model is shown);
  B no dict literal anywhere in `registry.py` repeats a constant key — the
    whole class, not just the two keys that happened to trip it;
  C the two keys are present (the fix must not delete a needed guidance row).

Offline and deterministic: an AST read of the source, plus one import.
"""
import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

_REGISTRY = os.path.join(REPO, "src", "longrun", "tools", "registry.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


with open(_REGISTRY, encoding="utf-8") as _fh:
    _src = _fh.read()
_tree = ast.parse(_src)


def _literal(v):
    """A hashable stand-in for a constant key, or None when it is not constant."""
    if isinstance(v, ast.Constant):
        try:
            hash(v.value)
        except TypeError:
            return None
        return (type(v.value).__name__, v.value)
    return None


# ---- B. no dict literal repeats a constant key -----------------------------
_dupes = []
for node in ast.walk(_tree):
    if not isinstance(node, ast.Dict):
        continue
    seen = {}
    for k in node.keys:
        key = _literal(k)
        if key is None:
            continue
        if key in seen:
            _dupes.append((k.lineno, key[1]))
        else:
            seen[key] = k.lineno
check("B1 no dict literal in registry.py repeats a constant key",
      not _dupes, _dupes[:8])

# ---- A + C. the effective guidance row for the two keys is present, one line
from longrun.tools import registry  # noqa: E402

_g = registry._SUBTOOL_GUIDANCE
for _key in ("sessions.goal", "sessions.stop"):
    _val = _g.get(_key)
    check("C %s has a guidance row" % _key, bool(_val))
    check("A %s resolves to a non-empty string" % _key,
          isinstance(_val, str) and bool(_val.strip()))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
