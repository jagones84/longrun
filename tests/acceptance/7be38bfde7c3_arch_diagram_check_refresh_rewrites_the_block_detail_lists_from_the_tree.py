#!/usr/bin/env python3
"""7be38bfde7c3 — arch_diagram_check --refresh rewrites the block detail lists from the tree

WHY (measured 2026-12-31): the spec's per-block `detail` list is DERIVED data —
every module of the subsystems the block maps to. It went stale by 24 modules and
2 edges, which made `scripts/arch_diagram_check.py` exit 1 while the stamped
diagrams kept claiming a 1:1 verification. Hand-writing the list is what goes
stale: `--refresh` recomputes every list from the tree in one call.

A single-file subsystem (watchdog) is named by its PATH, never by a bare module
stem — `Modules — watchdog.py (1): watchdog.py`.

Deterministic, offline, throwaway tree: no model, no network, no server.

Run: python3 tests/acceptance/7be38bfde7c3_arch_diagram_check_refresh_rewrites_the_block_detail_lists_from_the_tree.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHECK = os.path.join(REPO, "scripts", "arch_diagram_check.py")
CAND_REL = os.path.join(".agent", "docs", "diagrams",
                        "longrun-architecture.candidate.json")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _run(args):
    return subprocess.run([sys.executable, CHECK] + args,
                          capture_output=True, text=True, timeout=120)


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def build_tree(root):
    """A minimal tree: ONE subsystem (orbit) and a spec whose detail is stale."""
    _write(os.path.join(root, "src", "longrun", "orbit", "deck.py"), "x = 1\n")
    _write(os.path.join(root, "src", "longrun", "orbit", "view.py"), "y = 2\n")
    spec = {"schema_version": 1, "diagram_type": "architecture",
            "meta": {"title": "fixture"},
            "components": [{"id": "orbit", "type": "service", "label": "Orbit",
                            "detail": "stale text"}],
            "connections": []}
    _write(os.path.join(root, CAND_REL), json.dumps(spec, indent=2))


def main():
    tmp = tempfile.mkdtemp(prefix="arch-refresh-")
    try:
        build_tree(tmp)
        cand = os.path.join(tmp, CAND_REL)

        r = _run([tmp])
        check("a stale detail list makes the gate exit non-zero",
              r.returncode != 0 and "missing from block orbit" in r.stdout,
              (r.stdout + r.stderr)[-300:])

        r = _run([tmp, "--refresh"])
        check("--refresh exits 0 and reports the block it rewrote",
              r.returncode == 0 and "orbit" in r.stdout, r.stdout + r.stderr)

        spec = json.load(open(cand, encoding="utf-8"))
        detail = spec["components"][0].get("detail", "")
        check("the detail list names every module of the block's subsystem",
              "orbit/deck" in detail and "orbit/view" in detail, detail)
        check("the detail list carries the real module count",
              "orbit (2)" in detail, detail)

        r = _run([tmp])
        check("the gate is 1:1 after one refresh",
              r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr)

        before = json.load(open(cand, encoding="utf-8"))
        r = _run([tmp, "--refresh"])
        after = json.load(open(cand, encoding="utf-8"))
        check("--refresh is idempotent (a second run changes nothing)",
              before == after and "0 block detail list" in r.stdout, r.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
