#!/usr/bin/env python3
"""Count SILENT broad excepts in src/longrun — the fail-open audit metric.

A broad handler (`except Exception` / `except BaseException` / bare `except`,
or a tuple containing one) whose whole body is `pass` swallows every failure
in its try block. That is often deliberate — best-effort publish, cleanup
that must not mask the real outcome, an optional probe with an explicit
fallback — but the deliberateness has to be WRITTEN at the site, in the
repo's style (`except Exception:  # noqa: BLE001 — <reason>`), or the next
reader cannot tell a designed fail-open from a silently lost outcome.

This counts the sites with NO comment on the handler line or the `pass`
line: the uncommented residue of the 2026-12-15 audit (33 sites on base
6e0ed136, each then classified: reason comment, tightened type, or logged).
Fed to scripts/check.sh as a ratchet with baseline 0, so a NEW silent broad
except fails the guardrail while a reasoned one costs one comment.

Usage: python3 scripts/count_silent_excepts.py [repo_root]
Prints a single integer (the count).
"""
from __future__ import annotations

import ast
import io
import os
import sys
import tokenize

_BROAD = ("Exception", "BaseException")


def _is_broad(node: ast.expr | None) -> bool:
    if node is None:  # bare `except:` — broader than Exception
        return True
    if isinstance(node, ast.Name):
        return node.id in _BROAD
    if isinstance(node, ast.Tuple):
        return any(isinstance(elt, ast.Name) and elt.id in _BROAD
                   for elt in node.elts)
    return False


def _comment_lines(text: str) -> set[int]:
    lines: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                lines.add(tok.start[0])
    except (tokenize.TokenError, SyntaxError, IndentationError):
        pass
    return lines


def count(root: str) -> int:
    total = 0
    base = os.path.join(root, "src", "longrun")
    for dirpath, _dirs, filenames in os.walk(base):
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            try:
                text = open(path, encoding="utf-8").read()
                tree = ast.parse(text, path)
            except (OSError, SyntaxError):
                continue
            comments = _comment_lines(text)
            for node in ast.walk(tree):
                if not isinstance(node, ast.ExceptHandler):
                    continue
                if not _is_broad(node.type):
                    continue
                if len(node.body) != 1 or not isinstance(node.body[0], ast.Pass):
                    continue
                if any(node.lineno <= ln <= (node.end_lineno or node.lineno)
                       for ln in comments):
                    continue
                total += 1
    return total


def main() -> int:
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    print(count(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
