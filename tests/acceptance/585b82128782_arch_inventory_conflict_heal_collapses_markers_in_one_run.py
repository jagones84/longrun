#!/usr/bin/env python3
"""585b82128782 — arch inventory heals git conflict markers in one run.

WHY: autodebug 20261229-2050 — every evolve branch that regenerated the
arch inventory conflicted on merge in docs/ARCHITECTURE.md +
docs/diagrams/* (only the arch-stamp line differed), and re-running
scripts/arch_inventory.py LEFT the conflict hunk in place:
restamp_set did STAMP_RE.subn(..., count=1), so a conflicted stamp pair
was never harmonised and the tree kept <<<<<<< markers until hand-cleared.

This pin builds a temp tree whose generated docs carry conflict markers
around two stamp lines (plus one body hunk in a non-regenerated SVG),
runs the generator ONCE, and asserts: no markers remain, exactly one
fresh stamp per stamped file, the body hunk collapsed to its first
(HEAD) side, and `--check` passes.

Run: python3 tests/acceptance/585b82128782_arch_inventory_conflict_heal_collapses_markers_in_one_run.py

ALLOW-CONFLICT-MARKERS: the CONFLICT_MD fixture below is an intentional
conflict hunk the generator must heal, so this pin opts out of the
no-shipped-marker scan (083a6bba8d87).
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _run(cmd, cwd):
    # The generator's honest-stamp gate imports the harness package; the temp
    # checkout is a bare copy, so the package is reached the way a real run
    # reaches it — on PYTHONPATH from THIS repo. Without it the gate is
    # fail-closed and stamps nothing, which is proven by pin 1a0855271b59.
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "src"))
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60,
                          env=env)


CONFLICT_MD = """<<<<<<< HEAD
<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->
=======
<!-- arch-stamp: commit=bbbb222 date=2026-01-02 -->
>>>>>>> evo/some-branch
# Longrun Architecture

## Complete module inventory

<!-- arch-inventory:begin -->
stale
<!-- arch-inventory:end -->
"""

CONFLICT_SVG = """<?xml version="1.0"?>
<<<<<<< HEAD
<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->
<text>head-body</text>
=======
<!-- arch-stamp: commit=bbbb222 date=2026-01-02 -->
<text>branch-body</text>
>>>>>>> evo/some-branch
<svg></svg>
"""

CONFLICT_HTML = """<!DOCTYPE html>
<<<<<<< HEAD
<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->
=======
<!-- arch-stamp: commit=bbbb222 date=2026-01-02 -->
>>>>>>> evo/some-branch
<html><body>stale</body></html>
"""

DOCS_YAML = """arch_staleness:
  threshold_commits: 20
  files:
    - docs/ARCHITECTURE.md
    - docs/diagrams/architecture.svg
    - docs/diagrams/longrun-architecture-inventory.html
doc_review:
  register: docs/reviews.jsonl
  generated:
    - docs/diagrams/longrun-architecture-inventory.html
"""


def build_tree(root):
    os.makedirs(os.path.join(root, "scripts"))
    os.makedirs(os.path.join(root, "config"))
    os.makedirs(os.path.join(root, "docs", "diagrams"))
    os.makedirs(os.path.join(root, "src"))
    shutil.copy(os.path.join(REPO, "scripts", "arch_inventory.py"),
                os.path.join(root, "scripts", "arch_inventory.py"))
    with open(os.path.join(root, "config", "docs.yaml"), "w", encoding="utf-8") as f:
        f.write(DOCS_YAML)
    with open(os.path.join(root, "src", "sample.py"), "w", encoding="utf-8") as f:
        f.write("def hello():\n    return 1\n")
    with open(os.path.join(root, "docs", "ARCHITECTURE.md"), "w", encoding="utf-8") as f:
        f.write(CONFLICT_MD)
    with open(os.path.join(root, "docs", "diagrams", "architecture.svg"), "w", encoding="utf-8") as f:
        f.write(CONFLICT_SVG)
    with open(os.path.join(root, "docs", "diagrams",
                           "longrun-architecture-inventory.html"), "w", encoding="utf-8") as f:
        f.write(CONFLICT_HTML)
    _run(["git", "init", "-q"], root)
    _run(["git", "add", "-A"], root)
    _run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
          "commit", "-qm", "seed"], root)


MARKERS = ("<<<<<<<", ">>>>>>>", "\n=======\n")



def _load_module():
    spec = importlib.util.spec_from_file_location(
        "arch_inventory_under_test",
        os.path.join(REPO, "scripts", "arch_inventory.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def unit_checks():
    ai = _load_module()
    c = ai._collapse_conflicts
    check("unit: standard hunk keeps first side",
          c("a\n<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> b\nz\n") == "a\nours\nz\n")
    check("unit: diff3 base section dropped",
          c("<<<<<<< HEAD\nours\n||||||| base\nbase\n=======\ntheirs\n>>>>>>> b\nend\n") == "ours\nend\n")
    check("unit: unterminated hunk keeps first side, marker-free",
          c("x\n<<<<<<< HEAD\nours\n=======\ntheirs\n") == "x\nours\n")
    check("unit: hunk without separator ends at >>>>>>>",
          c("<<<<<<< HEAD\nours\n>>>>>>> b\nafter\n") == "ours\nafter\n")
    check("unit: nested <<<<<<< marker line dropped",
          c("<<<<<<< HEAD\n<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> b\n") == "ours\n")
    check("unit: clean text idempotent",
          c("plain\ntext\n") == "plain\ntext\n")
    check("unit: CRLF separator recognised",
          c("<<<<<<< HEAD\r\nours\r\n=======\r\ntheirs\r\n>>>>>>> b\r\nend\r\n") == "ours\r\nend\r\n")

def main():
    unit_checks()
    tmp = tempfile.mkdtemp(prefix="arch-heal-")
    try:
        build_tree(tmp)
        script = os.path.join(tmp, "scripts", "arch_inventory.py")
        _before = {rel: open(os.path.join(tmp, rel), encoding="utf-8").read()
                   for rel in ("docs/ARCHITECTURE.md",
                               "docs/diagrams/architecture.svg",
                               "docs/diagrams/longrun-architecture-inventory.html")}
        _rc = _run([sys.executable, script, "--check"], tmp)
        _after = {rel: open(os.path.join(tmp, rel), encoding="utf-8").read()
                  for rel in _before}
        check("--check on conflicted tree reports problems and mutates nothing",
              _rc.returncode != 0 and _before == _after,
              (_rc.stdout + _rc.stderr)[:300])
        r = _run([sys.executable, script, "--stamp", "abc1234"], tmp)
        check("one generator run on conflicted tree exits 0",
              r.returncode == 0, (r.stdout + r.stderr)[:400])

        stamped = ["docs/ARCHITECTURE.md",
                   "docs/diagrams/architecture.svg",
                   "docs/diagrams/longrun-architecture-inventory.html"]
        texts = {}
        for rel in stamped:
            with open(os.path.join(tmp, rel), encoding="utf-8") as f:
                texts[rel] = f.read()
        check("no conflict markers remain in any stamped file",
              all(not any(m in t for m in MARKERS) for t in texts.values()),
              [rel for rel, t in texts.items() if any(m in t for m in MARKERS)])
        check("exactly one stamp per file — and ONLY the generated output advanced",
              all(t.count("arch-stamp:") == 1 for t in texts.values())
              and "commit=abc1234" in texts["docs/diagrams/longrun-architecture-inventory.html"]
              and "aaaa111" in texts["docs/ARCHITECTURE.md"]
              and "aaaa111" in texts["docs/diagrams/architecture.svg"],
              {rel: t.count("arch-stamp:") for rel, t in texts.items()})
        # 2026-12-31 (operator): the stamp is a claim, so the generator refuses
        # every document it did NOT rewrite — here the prose and the SVG, which
        # keep the date of the last review nobody has recorded yet.
        check("the refusal is PRINTED by name, never a silent skip",
              "REFUSED" in r.stdout and "no review entry" in r.stdout,
              r.stdout[-300:])
        svg = texts["docs/diagrams/architecture.svg"]
        check("body hunk collapsed to first (HEAD) side",
              "head-body" in svg and "branch-body" not in svg, svg[:300])
        check("inventory body regenerated (sample.py listed)",
              "src/sample.py" in texts["docs/ARCHITECTURE.md"]
              and "src/sample.py" in
              texts["docs/diagrams/longrun-architecture-inventory.html"])

        r2 = _run([sys.executable, script, "--check"], tmp)
        check("--check passes after the healing run",
              r2.returncode == 0, (r2.stdout + r2.stderr)[:400])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
