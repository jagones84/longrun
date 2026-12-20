#!/usr/bin/env python3
"""e1ccd0c64975 — no acceptance test may call routing.save_config/update without redirecting the live file.

autodebug 20261217-2105 (630119551a60): `0774a5415e74_router_failed_model.py` called
`routing.save_config(...)` with NO `LONGRUN_ROUTING_LOCAL`/`LONGRUN_ROUTING_OVERLAY`
env redirect, so the save landed in the CHECKOUT's own gitignored
`config/routing.local.yaml` (76 bytes: roles.subagent pattern glm). That file then
shadows the shipped `config/routing.yaml` for every later test in the SAME checkout,
reddening ~8 pins that have nothing to do with routing — measured 1725/1745 with
FAIL=20, and 8 turned GREEN once the shadow file was removed.

`save_config` writes `_local_path()`, which honours `LONGRUN_ROUTING_LOCAL` (or the
legacy `LONGRUN_ROUTING_OVERLAY`). `update` (the POST /api/routing writer) calls
`save_config` (routing.py:621), so it leaks the SAME way and is scanned too. A test
that calls either MUST set one of those env names to a path inside its own tempdir.
This pin is the guard so the trap cannot come back.

How it reads a file: the call is searched in the module's AST (so a docstring or
string literal that MENTIONS save_config is not a call), and the redirect may be
set in any of the spellings the repo actually uses (`os.environ[...] = ...`,
`os.environ.setdefault`, `os.environ.update`, or a subprocess `env=` dict).

Run: python3 tests/acceptance/e1ccd0c64975_....py
"""
import ast
import re
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ACC = os.path.join(REPO, "tests", "acceptance")
SELF = os.path.basename(__file__)
ENV_NAMES = ("LONGRUN_ROUTING_LOCAL", "LONGRUN_ROUTING_OVERLAY")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _calls_routing_writer(src):
    """True when the CODE actually calls a ROUTING-module WRITER (save_config/update).

    AST, not text (a docstring mentioning the call is not a call), and scoped to
    the routing module: other modules EXpose a `save_config` too (registry,
    embedcfg, REG ...) and those are NOT this trap.
    """
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return False
    mods = set()          # local names bound to longrun.model.routing
    funcs = set()         # local names bound to routing.save_config directly
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "longrun.model.routing":
                    mods.add(a.asname or a.name.split(".")[-1])
        elif isinstance(node, ast.ImportFrom):
            if node.module == "longrun.model.routing":
                for a in node.names:
                    if a.name in ("save_config", "update"):
                        funcs.add(a.asname or a.name)
            # `from longrun.model import routing` — the shape every acceptance
            # test uses (`from longrun.model import rllm, routing`).
            if node.module == "longrun.model":
                for a in node.names:
                    if a.name == "routing":
                        mods.add(a.asname or a.name)
    if not mods and not funcs:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if isinstance(fn, ast.Attribute) and fn.attr in ("save_config", "update"):
            base = fn.value
            if isinstance(base, ast.Name) and base.id in mods:
                return True
        if isinstance(fn, ast.Name) and fn.id in funcs:
            return True
    return False


def _sets_redirect(src):
    """True when the module really SETS one of the two env names."""
    return ("os.environ[\"LONGRUN_ROUTING_LOCAL\"]" in src
            or "os.environ['LONGRUN_ROUTING_LOCAL']" in src
            or "os.environ[\"LONGRUN_ROUTING_OVERLAY\"]" in src
            or "os.environ['LONGRUN_ROUTING_OVERLAY']" in src
            or "LONGRUN_ROUTING_LOCAL" in src and "setdefault" in src
            or "LONGRUN_ROUTING_LOCAL" in src and ".update(" in src
            or any("LONGRUN_ROUTING_%s" % n in src
                   for n in ("LOCAL", "OVERLAY")) and "env=" in src)


def _points_at_checkout(src):
    """True when redirect names live file, incl. one var indirection (20261219-1355)."""
    live=set()
    for line in src.splitlines():
        code=line.split("#",1)[0]
        if "routing.local.yaml" in code and ("config" in code or "REPO" in code):
            mm=re.match(r"\s*([A-Za-z_]\w*)\s*=",code)
            if mm: live.add(mm.group(1))
    for line in src.splitlines():
        code=line.split("#",1)[0]
        if "LONGRUN_ROUTING_LOCAL" in code or "LONGRUN_ROUTING_OVERLAY" in code:
            if "routing.local.yaml" in code and ("config" in code or "REPO" in code): return True
            rhs=code.split("=",1)[-1]
            if any(re.search(r"\b"+re.escape(n)+r"\b",rhs) for n in live): return True
    return False


def _read(path):
    try:
        return open(path, encoding="utf-8").read()
    except OSError:
        return ""


files = [f for f in sorted(os.listdir(ACC))
         if f.endswith(".py") and f != SELF]
violations = []
saw_caller = False
for fname in files:
    src = _read(os.path.join(ACC, fname))
    if not src or not _calls_routing_writer(src):
        continue
    saw_caller = True
    if not _sets_redirect(src) or _points_at_checkout(src):
        violations.append("%s (sets=%s, checkout=%s)"
                          % (fname, _sets_redirect(src), _points_at_checkout(src)))

check("A1 at least one acceptance test calls a routing writer save_config/update (the pin is alive)",
      saw_caller)
check("A2 every such test redirects LONGRUN_ROUTING_LOCAL/OVERLAY to its own temp file",
      not violations, violations)

fixed = _read(os.path.join(ACC, "0774a5415e74_router_failed_model.py"))
check("B1 0774a5415e74 sets LONGRUN_ROUTING_LOCAL",
      _sets_redirect(fixed))
check("B2 its redirect does not point at the checkout's own routing.local.yaml",
      not _points_at_checkout(fixed))
check("B3 the redirect value is built from the test's TMP dir",
      'os.environ["LONGRUN_ROUTING_LOCAL"] = os.path.join(TMP' in fixed,
      [ln for ln in fixed.splitlines() if "LONGRUN_ROUTING_LOCAL" in ln][:2])
check("B4 the guard flags routing.update() too (the second writer entry point)",
      _calls_routing_writer(
          "from longrun.model import routing\n"
          "routing.update({'roles': {'chat': {'model': 'x'}}})\n"))

check("B5 guard flags indirect live redirect via variable", _points_at_checkout("LOCAL = os.path.join(REPO, 'config', 'routing.local.yaml')\nos.environ[\"LONGRUN_ROUTING_LOCAL\"] = LOCAL\n"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
