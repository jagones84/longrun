#!/usr/bin/env python3
"""ec59f9086383 — docs/CLI.md §3 lists EVERY route `forge.py` calls.

§3 ("Full endpoint coverage") states: "Every route `forge.py` calls is listed below, and `2bbf257b95b4`
pins that each one exists on the server under the same method". `2bbf257b95b4` pins the ROUTE table
(forge.ROUTES vs the server); NOTHING pinned that §3 LISTS it. On 2026-12-01 §3 omitted 20 routes
the CLI really calls — the embedding GETs and `embedding add/remove`, the whole `telegram` group,
`market plugin-scan`/`plugin-add`, the `mcp` POST variants, `providers add`/`default`,
`orbit/sessions`, and `checkpoints prune` — so its own opening sentence was false.

This parses the §3 table and asserts every `(method, path)` in `forge.ROUTES` has a row, with
placeholder tolerance (`<sid>` == `<id>`) and query stripping (`?force=1`).

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/ec59f9086383_cli_doc_route_coverage.py
"""
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1356-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _norm(p):
    """One path shape: drop the query, collapse any `<placeholder>` to `<>`."""
    return re.sub(r"<[^>]+>", "<>", str(p).split("?")[0])


def section3_rows(doc):
    """The (METHOD, normalized path) pairs the §3 table lists."""
    sec = doc.split("## 3. Full endpoint coverage", 1)[1].split("\n## 4", 1)[0]
    cells = set()
    for line in sec.splitlines():
        if not line.startswith("|"):
            continue
        parts = [c.strip() for c in line.strip("|").split("|")]
        if len(parts) < 2:
            continue
        meth = parts[0].strip("` ")
        if meth not in ("GET", "POST", "DELETE", "PATCH", "PUT"):
            continue
        for tok in re.findall(r"`([^`]+)`", parts[1]):
            cells.add((meth, _norm(tok.strip())))
    return cells


def missing_routes(routes, cells):
    """The `(method, path)` from `routes` with no §3 row (helper, separately testable)."""
    return sorted({(m, p) for (m, p) in routes if (m, _norm(p)) not in cells})


doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
routes = set(forge.ROUTES.values())
cells = section3_rows(doc)

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: a fabricated route is reported missing",
      missing_routes({("GET", "/api/zzz-nope")}, cells) == [("GET", "/api/zzz-nope")])
check("self-test: a listed route is not reported",
      missing_routes({("GET", "/api/status")}, cells) == [])

# ---- 1. floors --------------------------------------------------------------
check("§3 lists a substantial table (>= 90 rows)", len(cells) >= 90, "cells=%d" % len(cells))
check("forge.ROUTES is non-trivial (>= 90 pairs)", len(routes) >= 90, "routes=%d" % len(routes))

# ---- 2. the requirement -----------------------------------------------------
miss = missing_routes(routes, cells)
check("every route forge.py calls is listed in docs/CLI.md §3 (%d)" % len(routes),
      not miss, "missing=%s" % miss)

# ---- 3. the claim this pin enforces is still stated -------------------------
check("§3 still claims full CLI-route coverage",
      "Full endpoint coverage" in doc and "Every route" in doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
