#!/usr/bin/env python3
"""Count private cross-module ATTRIBUTE reaches in src/longrun.

A "private cross-module attribute reach" is `mod._name` — an attribute read on a
module object where the attribute is private (leading underscore) and the module
belongs to a DIFFERENT module than the reader. The public-import ratchet
(scripts/count_private_imports.py) covers `from mod import _name`; this one covers
the sibling leak, reaching the same internals through `mod._name`. Together they
are the encapsulation metric, fed to scripts/check.sh as a ratchet so it can only
go down.

Usage: python3 scripts/count_private_attrs.py [repo_root]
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


def _module_aliases(tree: ast.AST, cur_mod: str, known: set[str]) -> dict[str, str]:
    """local name -> dotted module name, for imports that bind a MODULE."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                target = alias.name if alias.asname else alias.name.split(".")[0]
                if target in known:
                    aliases[bound] = target
        elif isinstance(node, ast.ImportFrom):
            from_mod = resolve(cur_mod, node.module, node.level)
            for alias in node.names:
                if alias.name == "*":
                    continue
                target = f"{from_mod}.{alias.name}" if from_mod else alias.name
                if target in known:
                    aliases[alias.asname or alias.name] = target
    return aliases


def count(root: str) -> int:
    mods = modules(root)
    known = set(mods)
    total = 0
    for mod, path in mods.items():
        try:
            tree = ast.parse(open(path, encoding="utf-8").read(), path)
        except SyntaxError:
            continue
        aliases = _module_aliases(tree, mod, known)
        if not aliases:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute):
                continue
            if not is_private(node.attr):
                continue
            value = node.value
            if not isinstance(value, ast.Name):
                continue
            owner = aliases.get(value.id)
            if owner and owner != mod:
                total += 1
    return total


def main() -> int:
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    print(count(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
