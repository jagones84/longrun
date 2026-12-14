#!/usr/bin/env python3
"""48517438659f — the server module has no unconditional top-level raise.

WHY (2026-12-14, evo/watchdog-failed-20261214-220637): merge 14858ffa carried a
deliberate drill break — a bare `raise RuntimeError("drill2: …")` at the END of
`src/longrun/core/server.py`, outside any `if __name__` guard. Every boot died at
import and the watchdog rolled the checkout back. The repair removes the block;
this pin reads the source as an AST (no import of the harness, so it still runs
on a tree that cannot boot) and refuses any unconditional top-level Raise.
"""
import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.join(REPO, "src", "longrun", "core", "server.py")

source = open(SERVER, encoding="utf-8").read()
tree = ast.parse(source)
top_raises = [n for n in tree.body if isinstance(n, ast.Raise)]

ok = not top_raises
detail = ""
if not ok:
    detail = " :: " + ", ".join("line %d: %s" % (n.lineno, ast.unparse(n)[:60])
                                 for n in top_raises)
print(("PASS " if ok else "FAIL ")
      + "server.py has no unconditional top-level raise (the harness can boot)" + detail)
sys.exit(0 if ok else 1)
