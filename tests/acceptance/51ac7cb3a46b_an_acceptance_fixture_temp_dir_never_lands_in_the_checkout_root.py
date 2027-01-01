#!/usr/bin/env python3
"""PIN — an acceptance fixture temp dir never lands in the CHECKOUT ROOT.

autodebug 20270101-0507 (severity low, leaked_temp_dir): `tempfile.mkdtemp(...
 dir=REPO)` mints its directory in the repository root, and the only cleanup was
`atexit.register(shutil.rmtree, ...)`. A battery that KILLS the process (timeout,
SIGKILL, crash) runs no atexit handler, so the directory stayed for ever as
untracked debris (`?? sf-v183ws-*`), and `git status --short` was non-empty — which
blocks `evolve.merge` and `restore_trunk` on the shared checkout.

The rule this pins: a test that needs its fixture INSIDE the repo puts it under
`<repo>/.longrun/scratch/`, which is gitignored by `.longrun/` (`.gitignore:222`),
so a killed process cannot dirty the tree. A `mkdtemp` whose `dir=` names the REPO
root is the defect.

RED without the fix: 4 modules passed `dir=REPO` (e1ec6136c323, e1eecfed70f8,
ed5465b9220d, e3684d931378). GREEN after: none does, and `.longrun/` really is
gitignored so the scratch home is safe.

The detector is AST-based (evolve.review 2027-01-01): a regex over the text only
caught the literal `dir=REPO` and missed a wrapper (`dir=os.path.join(REPO, ...)`),
and a string-containment test passed on a comment. Here the CALL is parsed and its
`dir` argument judged on its own source segment.
"""
import ast
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ACC = os.path.join(REPO, "tests", "acceptance")
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _mkdtemp_dirs(text):
    """Every `dir=` expression of a `mkdtemp(...)` call in `text` (AST, not regex)."""
    out = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (func.attr if isinstance(func, ast.Attribute)
                else func.id if isinstance(func, ast.Name) else "")
        if name != "mkdtemp":
            continue
        for kw in node.keywords or ():
            if kw.arg == "dir":
                out.append((ast.get_source_segment(text, kw.value)
                            or ast.dump(kw.value), getattr(node, "lineno", 0)))
    return out


def _is_checkout_root(expr):
    """True when a `dir=` expression names the REPO ROOT (not the scratch home)."""
    low = str(expr or "").lower()
    if not low or "scratch" in low or ".longrun" in low:
        return False          # the sanctioned home (or no expression at all)
    return "repo" in low


# A — no acceptance module mints a fixture directory in the checkout ROOT.
# Recursive: an offender in a sub-directory counts too.
offenders = []
scanned = 0
for root, _dirs, files in os.walk(ACC):
    for fn in sorted(files):
        if not fn.endswith(".py"):
            continue
        path = os.path.join(root, fn)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        scanned += 1
        for expr, line in _mkdtemp_dirs(text):
            if _is_checkout_root(expr):
                offenders.append("%s:%s dir=%s" % (os.path.relpath(path, ACC), line, expr))
check("A1 no acceptance module mints its temp dir at the checkout root (AST)",
      not offenders, offenders)
check("A2 the scan really read the suite", scanned > 500, scanned)

# B — the detector really WOULD catch the defect shapes, not just the literal one.
for label, snippet, want in (
        ("B1 the literal dir=REPO", 'tempfile.mkdtemp(prefix="x-", dir=REPO)', True),
        ("B2 a wrapper dir=os.path.join(REPO, ...)",
         'tempfile.mkdtemp(dir=os.path.join(REPO, "t"))', True),
        ("B3 the scratch home is NOT a defect",
         'tempfile.mkdtemp(dir=os.path.join(REPO, ".longrun", "scratch"))', False),
        ("B4 no dir= at all is not a defect", 'tempfile.mkdtemp(prefix="x-")', False)):
    got = any(_is_checkout_root(e) for e, _ln in _mkdtemp_dirs(snippet))
    check(label, got is want, got)

# C — the fixture home the fix uses is gitignored, so a killed process cannot
# dirty the tree (the whole point: atexit does not run on SIGKILL).
try:
    r = subprocess.run(["git", "-C", REPO, "check-ignore", "-q", os.path.join(
        ".longrun", "scratch", "probe")], capture_output=True, timeout=30)
    check("C1 .longrun/scratch is gitignored (a leaked fixture there cannot dirty the tree)",
          r.returncode == 0, (r.stderr or b"").decode("utf-8", "replace")[:200])
except Exception as exc:  # noqa: BLE001
    check("C1 .longrun/scratch is gitignored (a leaked fixture there cannot dirty the tree)",
          False, exc)

# D — the four modules the register entry named now route their fixture through
# an expression that names the scratch home (judged on the CALL, not on prose).
for mod in ("e1ec6136c323_fs_edit_aliases.py",
            "e1eecfed70f8_fs_edit_heals_a_unique_stale_search_by_whitespace_and_blank_line_tolerant_re_anchor_and_refuses_when_ambiguous.py",
            "ed5465b9220d_hard.py", "e3684d931378_chat_core.py"):
    path = os.path.join(ACC, mod)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        text = ""
    dirs = [e for e, _ln in _mkdtemp_dirs(text) if e]
    ok = any(("_SCRATCH" in e or "scratch" in e.lower()) for e in dirs)
    check("D %s mints its fixture through the scratch home" % mod, ok, dirs)

print("\n%d/%d checks" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
