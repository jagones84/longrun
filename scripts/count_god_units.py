#!/usr/bin/env python3
"""Count OVERSIZED units in src/longrun — the cohesion metric.

Cohesion fails when one unit carries many concerns, and the decidable signature of
that is size: a module that has grown into a second concern, or a function that has
grown into a second function. Both are counted here as ONE number, fed to
scripts/check.sh as a ratchet so the count can only go down:

  * a MODULE whose file exceeds `_MODULE_MAX` physical lines
  * a top-level FUNCTION whose body exceeds `_FUNC_MAX` physical lines

Why a size rule and not a semantic one: "does this module do one thing" is not
mechanically decidable, size is (the same trade the repo already makes with ruff and
mypy — a rule the build can decide, ratcheted so existing debt is allowed and NEW
debt is not). The two thresholds are deliberately far above every focused module in
the tree, so this counts the god units and nothing else.

Usage: python3 scripts/count_god_units.py [repo_root]
Prints a single integer (the count).
"""
from __future__ import annotations

import ast
import os
import sys

#: A module over this many physical lines is carrying more than one concern.
_MODULE_MAX = 3000
#: A top-level function over this many physical lines is carrying more than one.
_FUNC_MAX = 400


def _modules(root: str) -> dict[str, str]:
    src = os.path.join(root, "src")
    found: dict[str, str] = {}
    for dirpath, _dirs, filenames in os.walk(os.path.join(src, "longrun")):
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            mod = os.path.relpath(path, src)[:-3].replace(os.sep, ".")
            if mod.endswith(".__init__"):
                mod = mod[: -len(".__init__")]
            found[mod] = path
    return found


def count(root: str) -> int:
    total = 0
    for _mod, path in _modules(root).items():
        try:
            text = open(path, encoding="utf-8").read()
            tree = ast.parse(text, path)
        except (OSError, SyntaxError):
            continue
        if len(text.splitlines()) > _MODULE_MAX:
            total += 1
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            span = node.end_lineno - node.lineno + 1
            if span > _FUNC_MAX:
                total += 1
    return total


def main() -> int:
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    print(count(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
