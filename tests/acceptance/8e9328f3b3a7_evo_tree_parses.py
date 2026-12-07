#!/usr/bin/env python3
"""8e9328f3b3a7 — every module under `src/longrun/` must PARSE, and the package must import.

Why this pin exists (2026-12-03, evo commit 5cf0740459bb): an evolution experiment
appended a truncated `def live_repair_broken(:` to the end of `src/longrun/__init__.py`.
`selfevolve.review` read the diff without complaint — a two-line addition, low risk — and
`merge` landed it, because nothing on the path between "edited a worktree" and
"restarted the unit" ever asked whether the tree still COMPILES. The unit then died in
`server.py:12` (`from longrun.core.server import main`) with `SyntaxError: invalid
syntax`, and the watchdog rolled the checkout back.

So the gate: a syntax error anywhere in the runtime package is caught here, in the
battery, before it can reach a boot. `ast.parse` on every file is cheap; importing the
package proves `__init__.py` itself is not just parseable but executable-up-to-import.

Deterministic: no server, no model, no network, temp stores only.
Run: python3 tests/acceptance/8e9328f3b3a7_evo_tree_parses.py
"""
import ast
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src", "longrun")

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# ---- A) every module under src/longrun/ parses -----------------------------
_bad = []
_parsed = 0
for _root, _dirs, _files in os.walk(SRC):
    _dirs[:] = [d for d in _dirs if d != "__pycache__"]
    for _f in sorted(_files):
        if not _f.endswith(".py"):
            continue
        _path = os.path.join(_root, _f)
        _parsed += 1
        try:
            with open(_path, "rb") as _fh:
                ast.parse(_fh.read(), filename=_path)
        except SyntaxError as _exc:
            _bad.append("%s:%s: %s" % (os.path.relpath(_path, REPO), _exc.lineno, _exc.msg))
        except Exception as _exc:  # noqa: BLE001 — an unreadable file is also a failure
            _bad.append("%s: %s" % (os.path.relpath(_path, REPO), _exc))

check("A1 every module under src/longrun/ parses", not _bad, _bad or "%d files" % _parsed)
check("A2 the walk actually found the package", _parsed > 100, "%d files parsed" % _parsed)

# ---- B) the package's own __init__ imports cleanly -------------------------
_tmp = tempfile.mkdtemp(prefix="sf-v1517-")
_env = dict(os.environ)
_env["LONGRUN_DATA_DIR"] = _tmp
_env["LONGRUN_AGENTS_FILE"] = os.path.join(_tmp, "agents.json")
_env["LONGRUN_JOBS_FILE"] = os.path.join(_tmp, "jobs.json")
_env["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
_env["LONGRUN_GRAPH_DIR"] = os.path.join(_tmp, "graphs")
_env["LONGRUN_DB"] = os.path.join(_tmp, "events.db")
_env["PYTHONPATH"] = os.path.join(REPO, "src")
os.makedirs(os.path.join(_tmp, "sessions"), exist_ok=True)
os.makedirs(os.path.join(_tmp, "graphs"), exist_ok=True)

_proc = subprocess.run(
    [sys.executable, "-c", "import longrun; print(longrun.__version__)"],
    capture_output=True, text=True, env=_env, cwd=REPO, timeout=120)
check("B1 `import longrun` succeeds in a clean environment",
      _proc.returncode == 0,
      (_proc.stderr or _proc.stdout or "").strip()[-800:])
check("B2 it exposes a version string",
      _proc.returncode == 0 and (_proc.stdout or "").strip() != "",
      (_proc.stdout or "").strip())

# ---- C) no file ENDS mid-definition (the exact shape of the 5cf0740 break) --
# A truncated paste leaves a trailing `def <name>(:` or an unclosed bracket. `ast.parse`
# already rejects both; this reports WHICH file, so the message names the root cause
# instead of only the 800th frame of a boot traceback.
_trailing = []
for _root, _dirs, _files in os.walk(SRC):
    _dirs[:] = [d for d in _dirs if d != "__pycache__"]
    for _f in sorted(_files):
        if not _f.endswith(".py"):
            continue
        _path = os.path.join(_root, _f)
        try:
            with open(_path, encoding="utf-8", errors="replace") as _fh:
                _last = [ln.rstrip() for ln in _fh.read().splitlines() if ln.strip()]
        except Exception:  # noqa: BLE001 — unreadable is already caught by A1
            continue
        if _last and _last[-1].lstrip().startswith("def ") and _last[-1].rstrip().endswith(("(", ":")):
            # a `def` line is a legitimate last line only when a body follows it; a file
            # whose final non-blank line IS the def signature is a truncated paste.
            _trailing.append(os.path.relpath(_path, REPO))
check("C1 no module ends on a bare `def` signature (truncated paste)", not _trailing, _trailing)

print("---")
passed = sum(results)
print("%d/%d PASS" % (passed, len(results)))
sys.exit(0 if passed == len(results) else 1)
