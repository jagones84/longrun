#!/usr/bin/env python3
"""f115ff90e6ff — the harness NAMES a running service whose build is older than the code.

The operator's standing rule is *"after any codebase mod, restart the app"*. Nothing
in the product said when that rule was broken: a forgotten restart left the operator
on an old build with no signal (measured live 2026-12-02: `webui/assets/editor.js`
was committed at 20:22 under a process that had started at 20:00; the 20:34 merge then
ran under a 20:33 process). This pins the new `core.diagnostics.service_freshness_issues`:
it compares the process start (`core.health.BOARD.started`, the same epoch `/api/build`
uses) with the newest REAL source mtime and emits ONE warning naming the file.

Contract pinned here:
  * a source newer than the process start is flagged (code/severity/file named);
  * a file only inside the grace window is NOT flagged (a press, not an edit);
  * `__pycache__` bytecode and dotted dirs are NEVER an edit;
  * a non-source file (`.md`/`.txt`) is NOT an edit;
  * a bad/absent `started` never raises (returns []);
  * the check is registered in `collect()`.

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/f115ff90e6ff_service_staleness.py
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import diagnostics as D  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _mk(root, rel, mtime):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("x\n")
    os.utime(path, (mtime, mtime))
    return path


with tempfile.TemporaryDirectory() as tmp:
    started = time.time()

    # ---- C) nothing newer than the process -> clean -------------------------
    _mk(tmp, "src/longrun/core/a.py", started - 100)
    _mk(tmp, "webui/index.html", started - 50)
    check("C nothing newer than the process is clean",
          D.service_freshness_issues(repo_root=tmp, started=started) == [])

    # ---- A) a newer source is flagged, with code/severity/file --------------
    _mk(tmp, "src/longrun/core/b.py", started + 30)
    iss = D.service_freshness_issues(repo_root=tmp, started=started)
    check("A a source newer than the process is flagged", len(iss) == 1, iss)
    check("A2 code + severity are the warning shape",
          bool(iss) and iss[0].get("code") == "service.stale"
          and iss[0].get("severity") == "warning", iss[:1])
    check("A3 the newer file is NAMED (not a generic sentence)",
          bool(iss) and "b.py" in (iss[0].get("message") or ""), iss[:1])
    check("A4 the file field carries the basename",
          bool(iss) and iss[0].get("file") == "b.py", iss[:1])

    # ---- B) __pycache__ / dotted dirs are never an edit --------------------
    _mk(tmp, "src/longrun/core/__pycache__/junk.py", started + 900)
    _mk(tmp, "src/longrun/core/__pycache__/b.cpython-312.pyc", started + 1000)
    _mk(tmp, "src/longrun/.hidden/h.py", started + 1100)
    iss_b = D.service_freshness_issues(repo_root=tmp, started=started)
    check("B __pycache__/dotted bytecode is ignored (still names b.py)",
          bool(iss_b) and "junk.py" not in (iss_b[0].get("message") or "")
          and "h.py" not in (iss_b[0].get("message") or "") and "b.py" in (iss_b[0].get("message") or ""),
          iss_b[:1])

    # ---- B2) a non-source file is not an edit ------------------------------
    _mk(tmp, "webui/notes.md", started + 2000)
    _mk(tmp, "src/longrun/data.txt", started + 3000)
    iss_b2 = D.service_freshness_issues(repo_root=tmp, started=started)
    check("B2 a .md/.txt newer than the process is ignored",
          bool(iss_b2) and "notes.md" not in (iss_b2[0].get("message") or "")
          and ".txt" not in (iss_b2[0].get("message") or ""), iss_b2[:1])

    # ---- D) a file only inside the grace window is NOT flagged -------------
    os.remove(os.path.join(tmp, "src/longrun/core/b.py"))
    _mk(tmp, "webui/assets/editor.js", started + 1)   # within _RESTART_GRACE
    iss_d = D.service_freshness_issues(repo_root=tmp, started=started)
    check("D a file within the grace window is not flagged",
          not any("editor.js" in (i.get("message") or "") for i in iss_d), iss_d)

    # ---- D2) a real edit past the grace IS flagged, under webui/ -----------
    _mk(tmp, "webui/assets/editor.js", started + 400)
    iss_d2 = D.service_freshness_issues(repo_root=tmp, started=started)
    check("D2 a webui/ edit past the grace is flagged",
          bool(iss_d2) and "editor.js" in (iss_d2[0].get("message") or ""), iss_d2[:1])

    # ---- E) a bad / falsy started never raises ----------------------------
    check("E a non-numeric started returns [] without raising",
          D.service_freshness_issues(repo_root=tmp, started="nope") == [])
    check("E2 a zero started returns []", D.service_freshness_issues(repo_root=tmp, started=0) == [])

# ---- F) source lock: the check is wired into collect() ---------------------
_SRC = open(os.path.join(REPO, "src/longrun/core/diagnostics.py"), encoding="utf-8").read()
check("F the freshness check is registered in collect()",
      '("service freshness", service_freshness_issues)' in _SRC)
check("F2 the check function exists", "def service_freshness_issues(" in _SRC)
check("F3 the bytecode dir is excluded from the scan",
      '"__pycache__"' in _SRC and "_FRESHNESS_SKIP_DIRS" in _SRC)

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
