#!/usr/bin/env python3
"""d4da06d07f72 — docs/CLI.md covers every live CLI parser and every ROUTES entry.

Audit (2026-12-28): 142 ROUTES entries in src/longrun/core/forge.py and 241
top-level argparse parsers built by forge._build_parser(), but most parser
names and 132 ROUTES keys were absent from docs/CLI.md.

This pin reads the LIVE parser (forge._build_parser()) and the ROUTES table
(forge.ROUTES) — never source regexes — and asserts:
  A. every top-level parser name appears in docs/CLI.md as a whole word;
  B. every ROUTES key appears in docs/CLI.md;
  C. every ROUTES (method, path) appears in docs/CLI.md (path without query);
  D. anti-vacuity: floors on the discovered counts, and a synthetic missing
     name is detected by the same word-boundary check.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/d4da06d07f72_cli_docs_cover_every_parser_and_route.py
"""
import argparse
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="cli-docs-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def appears_as_word(text, name):
    return re.search(r"(?<![A-Za-z0-9_-])" + re.escape(name) + r"(?![A-Za-z0-9_-])", text) is not None


def main():
    cli_path = os.path.join(REPO, "docs", "CLI.md")
    with open(cli_path, encoding="utf-8") as f:
        cli = f.read()
    ap = forge._build_parser()
    parsers = {}
    for act in ap._actions:
        if isinstance(act, argparse._SubParsersAction):
            parsers = dict(act.choices)
    routes = dict(forge.ROUTES)
    check("D0 floors: >=200 parsers and >=100 ROUTES discovered",
          len(parsers) >= 200 and len(routes) >= 100,
          f"parsers={len(parsers)} routes={len(routes)}")
    check("D1 anti-vacuity: a synthetic missing parser name is detected",
          not appears_as_word(cli, "definitely-not-a-real-forge-parser-xyz"))
    missing_parsers = [n for n in sorted(parsers) if not appears_as_word(cli, n)]
    check("A every live parser name appears in docs/CLI.md",
          not missing_parsers,
          ("missing: " + ", ".join(missing_parsers)) if missing_parsers else f"{len(parsers)} parsers")
    missing_keys = [n for n in sorted(routes) if not appears_as_word(cli, n)]
    check("B every ROUTES key appears in docs/CLI.md",
          not missing_keys,
          ("missing: " + ", ".join(missing_keys)) if missing_keys else f"{len(routes)} routes")
    missing_routes = []
    for key in sorted(routes):
        method, path = routes[key]
        base = path.split("?", 1)[0]
        if base not in cli or method not in cli:
            missing_routes.append(f"{key} ({method} {path})")
    check("C every ROUTES method+path appears in docs/CLI.md",
          not missing_routes,
          ("missing: " + "; ".join(missing_routes)) if missing_routes else f"{len(routes)} routes")
    failed = results.count(False)
    print(f"{len(results) - failed}/{len(results)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
