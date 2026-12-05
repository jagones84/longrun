#!/usr/bin/env python3
"""Count private cross-module imports in src/longrun.

A "private cross-module import" is an `from <module> import _name` (or a leading
underscore name) where the imported name lives in a DIFFERENT module than the
importer: the importer is reaching into another module's internals instead of its
public API (encapsulation). The number is a design metric, not a lint — it is fed
to scripts/check.sh as a ratchet so it can only go down.

Usage: python3 scripts/count_private_imports.py [repo_root]
Prints a single integer (the count).
"""
from __future__ import annotations

import ast
import os
import sys


def modules(root: str) -> dict[str, str]:
    src = os.path.join(root, "src")
    found: dict[str, str] = {}
    for dirpath, _dirs, filenames in os.walk(os.path.join(src, "longrun")):
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, src)
            mod = rel[:-3].replace(os.sep, ".")
            if mod.endswith(".__init__"):
                mod = mod[: -len(".__init__")]
            found[mod] = path
    return found


def resolve(cur_mod: str, node_module: str | None, level: int) -> str:
    """Resolve a possibly-relative module reference to an absolute dotted name."""
    if level == 0:
        return node_module or ""
    parts = cur_mod.split(".")
    if not cur_mod.endswith("__init__"):
        base = parts[:-1]
    else:
        base = parts
    up = level - 1
    if up:
        base = base[:-up] if up <= len(base) else []
    if node_module:
        return ".".join(base + node_module.split("."))
    return ".".join(base)


def is_private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def count(root: str) -> int:
    total = 0
    for mod, path in modules(root).items():
        try:
            tree = ast.parse(open(path, encoding="utf-8").read(), path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            from_mod = resolve(mod, node.module, node.level)
            for alias in node.names:
                name = alias.name
                target = f"{from_mod}.{name}" if from_mod else name
                base_mod = target.rsplit(".", 1)[0] if "." in target else from_mod
                if is_private(name) and base_mod and base_mod != mod:
                    total += 1
    return total


def main() -> int:
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    print(count(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
