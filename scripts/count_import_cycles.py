#!/usr/bin/env python3
"""Count EAGER import cycles in src/longrun.

A module graph is built from module-level (eager) imports only: an `import` or
`from ... import ...` that actually runs when the module is imported. Imports
deferred behind a function body or an `if TYPE_CHECKING:` guard are lazy, so they
do not create a runtime cycle and are ignored.

The count is the number of strongly-connected components (Tarjan) with MORE THAN
ONE module — i.e. the number of distinct eager import cycles. A cycle forces the
two modules to be understood together and entangled (coupling), so the metric is
fed to scripts/check.sh as a ratchet that can only go down.

Usage: python3 scripts/count_import_cycles.py [repo_root]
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


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def _eager_imports(tree: ast.AST, cur_mod: str, known: set[str]) -> set[str]:
    """Targets imported eagerly (at module import time) as dotted module names."""
    out: set[str] = set()

    def walk(body: list[ast.stmt]) -> None:
        for node in body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name
                    if name in known:
                        out.add(name)
                    # an import of a.b.c eagerly binds the parent packages too
                    parts = name.split(".")
                    for i in range(1, len(parts)):
                        parent = ".".join(parts[:i])
                        if parent in known:
                            out.add(parent)
            elif isinstance(node, ast.ImportFrom):
                from_mod = resolve(cur_mod, node.module, node.level)
                if not from_mod:
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    target = f"{from_mod}.{alias.name}"
                    if target in known:
                        out.add(target)
                if from_mod in known:
                    out.add(from_mod)
            elif isinstance(node, ast.If):
                if _is_type_checking(node.test):
                    continue  # TYPE_CHECKING block: lazy, ignore
                walk(node.body)
                walk(node.orelse)
            elif isinstance(node, ast.Try):
                walk(node.body)
                for handler in node.handlers:
                    walk(handler.body)
                walk(node.orelse)
                walk(node.finalbody)
            # FunctionDef / ClassDef / With / etc.: any import nested inside a
            # function is lazy. Class bodies run eagerly but rarely import;
            # skipping them only under-counts, never over-counts.

    walk(tree.body)
    return out


def _tarjan(graph: dict[str, set[str]]) -> list[list[str]]:
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: dict[str, bool] = {}
    stack: list[str] = []
    counter = [0]
    sccs: list[list[str]] = []

    import sys as _sys

    _sys.setrecursionlimit(10000)

    def strong(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack[v] = True
        for w in graph.get(v, ()):  # noqa: SIM118
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif on_stack.get(w):
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack[w] = False
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    for v in graph:
        if v not in index:
            strong(v)
    return sccs


def count(root: str) -> int:
    mods = modules(root)
    known = set(mods)
    graph: dict[str, set[str]] = {m: set() for m in mods}
    for mod, path in mods.items():
        try:
            tree = ast.parse(open(path, encoding="utf-8").read(), path)
        except SyntaxError:
            continue
        for target in _eager_imports(tree, mod, known):
            if target != mod:
                graph[mod].add(target)
    return sum(1 for comp in _tarjan(graph) if len(comp) > 1)


def main() -> int:
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    print(count(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
