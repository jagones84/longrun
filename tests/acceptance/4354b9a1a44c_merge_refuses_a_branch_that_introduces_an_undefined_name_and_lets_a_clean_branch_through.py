#!/usr/bin/env python3
"""4354b9a1a44c — the merge gate refuses a branch that introduces an undefined name.

WHY: 2026-12-18, `_send_upload` lost its `chat_id` parameter while its body still
wrote `_field("chat_id", chat_id)`. Every Telegram voice note died with
`NameError: name 'chat_id' is not defined`, swallowed by a best-effort except, and
the merge landed: `evolve.review` read the method, reported many findings, and
missed the undefined name; no static check ran on the branch at all.

The merge gate now runs the one static check a machine can settle in a second —
ruff F821 over the Python files the branch touches — and refuses BEFORE the
restore point is torn, naming the name and the path.

Covers:
  A  a branch that introduces an undefined name is REFUSED, names it, and leaves
     the tree untouched (no merge, no restore point)
  B  a clean branch merges normally (the gate is not a blanket brake)
  C  a PRE-EXISTING undefined name on the trunk never blocks an unrelated merge
     (the gate counts only what the BRANCH introduces)
  D  the helper reports `skipped` (never a silent pass) when ruff is absent

Deterministic and offline: throwaway repos under a temp dir; no model, no network.
Run: python3 tests/acceptance/4354b9a1a44c_...py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:600]) if detail and not ok else ""))


def git(*argv, cwd=None):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


_TMPDIRS = []


def make_repo(tag):
    tmp = tempfile.mkdtemp(prefix="evo-undef-%s-" % tag)
    _TMPDIRS.append(tmp)
    shared, evo_root = os.path.join(tmp, "shared"), os.path.join(tmp, "evo")
    os.makedirs(shared)
    os.makedirs(evo_root)
    for a in (("init",), ("config", "user.email", "t@t"), ("config", "user.name", "t"),
              ("checkout", "-b", "trunk")):
        git(*a, cwd=shared)
    return shared, evo_root


def env(shared, evo_root):
    os.environ["LONGRUN_EVO_REPO"] = shared
    os.environ["LONGRUN_EVO_ROOT"] = evo_root
    os.environ["LONGRUN_EVO_MERGE"] = "trunk"
    os.environ["LONGRUN_EVO_BASE"] = "trunk"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"


def worktree(shared, evo_root, name):
    wt = os.path.join(evo_root, "evo-" + name)
    git("worktree", "add", "-b", "evo/" + name, wt, cwd=shared)
    return wt


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


from longrun.core import evolution  # noqa: E402

# The gate needs ruff; point PATH at the one this checkout uses so the pin does
# not depend on the caller's shell.
_ruff = os.path.join(REPO_ROOT, ".venv", "bin", "ruff")
if os.path.isfile(_ruff):
    os.environ["PATH"] = os.path.join(REPO_ROOT, ".venv", "bin") + os.pathsep + os.environ.get("PATH", "")

# ---- A: the branch introduces an undefined name -> refused -------------------
shared, evo_root = make_repo("a")
write(os.path.join(shared, "m.py"), "def send(method, name):\n    return _field('x', name)\n")
git("add", "m.py", cwd=shared)
git("commit", "-m", "base", cwd=shared)
wt = worktree(shared, evo_root, "undef")
# the branch drops the parameter the body still uses
write(os.path.join(wt, "m.py"),
      "def send(method, name):\n    return _field('chat_id', chat_id)\n")
git("commit", "-am", "evo(undef): refactor signature", cwd=wt)
env(shared, evo_root)
out = evolution.merge("undef")
check("A1 the undefined name refuses the merge", out.get("ok") is False, out)
check("A2 the error names the undefined name",
      "chat_id" in str(out.get("error") or ""), out.get("error"))
check("A3 undefined_names names the file and the name",
      any(x.get("path") == "m.py" and any("chat_id" in n for n in x.get("names") or [])
          for x in (out.get("undefined_names") or [])), out.get("undefined_names"))
check("A4 the tree is untouched (no merge happened)",
      open(os.path.join(shared, "m.py"), encoding="utf-8").read()
      == "def send(method, name):\n    return _field('x', name)\n",
      open(os.path.join(shared, "m.py"), encoding="utf-8").read())
check("A5 no restore point was torn",
      not git("tag", "-l", "evo/pre-merge-undef", cwd=shared).stdout.strip())

# ---- B: a clean branch still merges -----------------------------------------
shared, evo_root = make_repo("b")
write(os.path.join(shared, "m.py"), "def send(method, name):\n    return name\n")
git("add", "m.py", cwd=shared)
git("commit", "-m", "base", cwd=shared)
wt = worktree(shared, evo_root, "clean")
write(os.path.join(wt, "m.py"), "def send(method, name):\n    return str(name)\n")
git("commit", "-am", "evo(clean): use str()", cwd=wt)
env(shared, evo_root)
out = evolution.merge("clean")
check("B1 a clean branch merges", out.get("ok") is True, out)
check("B2 the change is on the trunk",
      "str(name)" in open(os.path.join(shared, "m.py"), encoding="utf-8").read())

# ---- C: a PRE-EXISTING undefined name does not block an unrelated merge -----
shared, evo_root = make_repo("c")
write(os.path.join(shared, "m.py"), "def old():\n    return legacy_name\n")
write(os.path.join(shared, "other.py"), "x = 1\n")
git("add", "m.py", "other.py", cwd=shared)
git("commit", "-m", "base", cwd=shared)
wt = worktree(shared, evo_root, "unrelated")
write(os.path.join(wt, "other.py"), "x = 2\n")
git("commit", "-am", "evo(unrelated): bump x", cwd=wt)
env(shared, evo_root)
out = evolution.merge("unrelated")
check("C1 a pre-existing undefined name does not block the merge",
      out.get("ok") is True, out)
check("C2 the trunk still carries the legacy name (not touched)",
      "legacy_name" in open(os.path.join(shared, "m.py"), encoding="utf-8").read())

# ---- D: no ruff -> a DECLARED skip, never a silent pass -----------------------
# The gate resolves ruff from `<repo>/.venv/bin/ruff` (absent in a throwaway repo)
# then PATH; an empty PATH must therefore read as an explicit "skipped".
_shared_d, _evo_d = make_repo("d")
write(os.path.join(_shared_d, "m.py"), "x = 1\n")
git("add", "m.py", cwd=_shared_d)
git("commit", "-m", "base", cwd=_shared_d)
_saved_path = os.environ.get("PATH", "")
_empty = tempfile.mkdtemp(prefix="no-ruff-")
try:
    os.environ["PATH"] = _empty
    env(_shared_d, _evo_d)
    _no_ruff = evolution.undefined_names("trunk", "trunk")
finally:
    os.environ["PATH"] = _saved_path
    shutil.rmtree(_empty, ignore_errors=True)
check("D1 without ruff the gate DECLARES a skip instead of passing silently",
      _no_ruff.get("ok") is True and bool(_no_ruff.get("skipped")),
      _no_ruff)
if evolution._ruff_bin():
    _r2 = evolution.undefined_names("trunk", "trunk")
    check("D2 with ruff the gate measures and declares no skip",
          _r2.get("skipped") == "", _r2)
else:
    print("SKIP D2 — no ruff resolvable in this environment")

# ---- E: a PRE-EXISTING undefined name in the SAME touched file, shifted ------
# The branch only inserts a line ABOVE the legacy name: the finding is not new, so
# the gate must key it by NAME, never by line number.
shared, evo_root = make_repo("e")
write(os.path.join(shared, "m.py"),
      "def old():\n    return legacy_name\n")
git("add", "m.py", cwd=shared)
git("commit", "-m", "base", cwd=shared)
wt = worktree(shared, evo_root, "shift")
write(os.path.join(wt, "m.py"),
      "# a new comment line\ndef old():\n    return legacy_name\n")
git("commit", "-am", "evo(shift): comment above the legacy name", cwd=wt)
env(shared, evo_root)
out = evolution.merge("shift")
check("E1 a shifted PRE-EXISTING undefined name does not block the merge",
      out.get("ok") is True, out)

# ---- F: a ruff that cannot run is DECLARED, not a silent pass ----------------
_fake = tempfile.mkdtemp(prefix="fake-ruff-")
_TMPDIRS.append(_fake)
_bad_ruff = os.path.join(_fake, "ruff")
with open(_bad_ruff, "w", encoding="utf-8") as f:
    f.write("#!/bin/sh\necho 'not json' >&2\nexit 3\n")
os.chmod(_bad_ruff, 0o755)
_shared_f, _evo_f = make_repo("f")
write(os.path.join(_shared_f, "m.py"), "x = 1\n")
git("add", "m.py", cwd=_shared_f)
git("commit", "-m", "base", cwd=_shared_f)
# a SECOND commit touching m.py, so the diff range under test is not empty
write(os.path.join(_shared_f, "m.py"), "x = 2\n")
git("commit", "-am", "touch m.py", cwd=_shared_f)
_save_path = os.environ.get("PATH", "")
_orig_bin = evolution._ruff_bin
try:
    evolution._ruff_bin = lambda: _bad_ruff
    env(_shared_f, _evo_f)
    _r = evolution.undefined_names("HEAD~1", "HEAD")
finally:
    evolution._ruff_bin = _orig_bin
    os.environ["PATH"] = _save_path
check("F1 a broken ruff is declared in the result, never folded into ok",
      bool(_r.get("error")) and _r.get("checked") == 0, _r)

for _d in _TMPDIRS:
    shutil.rmtree(_d, ignore_errors=True)

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
