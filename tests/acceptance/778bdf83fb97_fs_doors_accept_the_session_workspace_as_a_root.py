#!/usr/bin/env python3
"""778bdf83fb97 — the fs doors accept the SESSION WORKSPACE as an allowed root.

2026-12-07 (operator: "/Repositories/MyRepos is mine, another user may install
elsewhere ... any user cloning in any folder shall not experience faults"). The
shipped roots are `.` (this clone) + `~/Repositories`; a fresh user has no such
folder, so opening a project elsewhere and calling `fs.write` failed with
"path outside allowed roots" — while `shell.exec` already ran in that folder as
its cwd. Measured on this tree with a /tmp workspace: fs.write AND fs.read both
returned `path 'hello.txt' outside allowed roots ['.', '~/Repositories']`.

THE FIX: `resolve_path` treats the explicit workspace as a root too. It stays a
boundary: a path outside BOTH the workspace and the configured roots is still
refused, and `../` from the workspace cannot escape it.

Deterministic, offline: temp dirs only; no model, no server.
Run: python3 tests/acceptance/778bdf83fb97_fs_doors_accept_the_session_workspace_as_a_root.py
"""
import atexit
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Isolate the bootstrap config BEFORE importing the package: the operator's own
# `approvals.mode=full` lifts the roots, so without this the refusal cases would
# pass for the wrong reason (and never exercise the boundary under test).
TMP = tempfile.mkdtemp(prefix="sf-778-")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("home", "cfg", "data", "sessions"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.tools import registry, tools  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# Both under /tmp: guaranteed OUTSIDE `.` and the usual `~/Repositories` root.
WS = tempfile.mkdtemp(prefix="sf-ws-")
OUT = tempfile.mkdtemp(prefix="sf-out-")
atexit.register(lambda: shutil.rmtree(WS, ignore_errors=True))
atexit.register(lambda: shutil.rmtree(OUT, ignore_errors=True))

ROOTS = registry.tool_spec("fs.write")["roots"]

# ---- A: resolution ---------------------------------------------------------
p, err = registry.resolve_path("notes.txt", ROOTS, base=WS)
check("A1 a relative path in the workspace is allowed",
      err is None and p == os.path.join(WS, "notes.txt"), "%s err=%s" % (p, err))

p2, err2 = registry.resolve_path(os.path.join(WS, "sub", "x.txt"), ROOTS, base=WS)
check("A2 an absolute path inside the workspace is allowed", err2 is None, err2)

p3, err3 = registry.resolve_path(os.path.join(OUT, "z.txt"), ROOTS, base=WS)
check("A3 a path outside workspace+roots is STILL refused",
      err3 is not None and "outside allowed roots" in err3, err3)

p4, err4 = registry.resolve_path(
    os.path.join("..", os.path.basename(OUT), "z.txt"), ROOTS, base=WS)
check("A4 ../ out of the workspace is refused", err4 is not None, err4)

p5, err5 = registry.resolve_path(os.path.join(WS, "n.txt"), ROOTS)
check("C1 without a workspace the configured roots are unchanged",
      err5 is not None and "outside allowed roots" in err5, err5)

# ---- B: the real tool handler (the reported failure) -----------------------
r1 = tools.execute("fs.write", {"path": "hello.txt", "content": "hi\n",
                                "workspace": WS})
check("B1 fs.write lands in a workspace outside the shipped roots",
      bool(r1.get("ok")) and os.path.isfile(os.path.join(WS, "hello.txt")), r1)

r2 = tools.execute("fs.read", {"path": "hello.txt", "workspace": WS})
check("B2 fs.read reads it back", r2.get("ok") and r2.get("content") == "hi\n", r2)

r3 = tools.execute("fs.write", {"path": os.path.join(OUT, "nope.txt"),
                                "content": "x", "workspace": WS})
check("B3 fs.write outside workspace+roots is refused",
      not r3.get("ok") and "outside allowed roots" in (r3.get("error") or ""), r3)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
