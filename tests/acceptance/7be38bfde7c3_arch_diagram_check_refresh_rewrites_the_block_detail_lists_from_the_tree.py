#!/usr/bin/env python3
"""7be38bfde7c3 — the diagram spec carries no `detail`; coverage is the inventory

WHY (measured 2026-12-31): archify PAINTS a component's `detail` string into the
page as one numbered 13px line per block — 28 lines / 3926 chars of raw module
paths on the shipped SVG (35 / 5091 with the 2026-12-31 spec). A module list
painted into a diagram is a rendering defect, and no other schema field can hold
it (sublabel/tag overflow ~2099px vs 152 available, sources max 3 items,
explanation maxLength 1200).

The contract this pin locks: the module list lives in the GENERATED INVENTORY
(`docs/ARCHITECTURE.md` §Complete module inventory, written by
`scripts/arch_inventory.py`); the diagram spec carries no `detail` at all, and
`arch_diagram_check.py --refresh` STRIPS one if it is there.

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
    for i in range(50):
        _write(os.path.join(root, "src", "longrun", "orbit", "m%02d.py" % i),
               "x = %d\n" % i)
    inv = ["# fixture arch", "", "## Complete module inventory", ""]
    inv += ["- `src/longrun/orbit/m%02d.py`: `x`" % i for i in range(50)]
    _write(os.path.join(root, "docs", "ARCHITECTURE.md"), "\n".join(inv) + "\n")
    spec = {"schema_version": 1, "diagram_type": "architecture",
            "meta": {"title": "fixture"},
            "components": [{"id": "orbit", "type": "backend", "label": "Orbit",
                            "detail": "Modules - orbit: PAINTED"}],
            "connections": []}
    _write(os.path.join(root, CAND_REL), json.dumps(spec, indent=2))


def main():
    tmp = tempfile.mkdtemp(prefix="arch-detail-contract-")
    try:
        build_tree(tmp)
        cand = os.path.join(tmp, CAND_REL)

        r = _run([tmp])
        check("a spec carrying `detail` fails the gate by name",
              r.returncode != 0 and "`detail`" in r.stdout,
              (r.stdout + r.stderr)[-300:])

        r = _run([tmp, "--refresh"])
        check("--refresh exits 0 and reports the component it stripped",
              r.returncode == 0 and "orbit" in r.stdout, r.stdout + r.stderr)

        spec = json.load(open(cand, encoding="utf-8"))
        check("`detail` is gone from the spec after the strip",
              "detail" not in spec["components"][0], spec["components"][0])

        r = _run([tmp])
        check("the gate is 1:1 once the inventory holds the module list",
              r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr)

        before = json.load(open(cand, encoding="utf-8"))
        r = _run([tmp, "--refresh"])
        after = json.load(open(cand, encoding="utf-8"))
        check("--refresh is idempotent (a second run changes nothing)",
              before == after and "stripped `detail` from 0" in r.stdout, r.stdout)

        inv = os.path.join(tmp, "docs", "ARCHITECTURE.md")
        text = open(inv, encoding="utf-8").read().replace(
            "- `src/longrun/orbit/m00.py`: `x`\n", "")
        open(inv, "w", encoding="utf-8").write(text)
        r = _run([tmp])
        check("a module missing from the inventory reddens the gate",
              r.returncode != 0 and "m00" in r.stdout, r.stdout[-300:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
