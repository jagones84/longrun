#!/usr/bin/env python3
"""d660fefb9cc0 — the shell door cannot bypass the Python write gate with `python -c` (JAG-510/C9).

`matrix_guard.check_shell_command` judges a shell command's write TARGETS. A
`python3 -c "open('src/longrun/x','w')"` line has NO target for it to see — Python
writes through `open`, not a shell redirect — so it quietly overwrote the Nucleous
while the `python.run` tool's own AST gate never ran (the code went through
`shell`). `check_shell_command` now extracts each `python* -c <code>` line
(quote-aware, via `shlex`) and routes the code through `check_python_write`, so the
shell door is no longer a way AROUND the Python gate.

What this pins:
  A  a literal (and folded-constant) Nucleous write in `python* -c` is DENIED
  B  legitimate snippets are UNCHANGED (no write, a Matrix/tmp target, a dynamic
     path, a script FILE rather than `-c`)

Deterministic: no model, no network, no server.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.tools import matrix_guard as mg  # noqa: E402

mg.nucleous_write_unlocked = lambda: False   # force the guard on (the default)

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def denied(cmd):
    return mg.check_shell_command(cmd)[0] is False


def allowed(cmd):
    return mg.check_shell_command(cmd)[0] is True


# ── A · the python -c bypass is closed ──────────────────────────────────────
check("A1 a literal Nucleous write via `python3 -c` is denied",
      denied("""python3 -c 'open("src/longrun/y","w").write("x")'"""))
check("A2 `python -c` (no 3) is denied too",
      denied("""python -c 'open("src/longrun/y","w")'"""))
check("A3 a folded `os.path.join` target is denied",
      denied("""python3 -c 'import os; open(os.path.join("src/longrun","y"),"w")'"""))
check("A4 a folded `+` target is denied",
      denied("""python3 -c 'open("src/longrun/"+"y","w")'"""))
check("A5 the check survives a leading `cd`",
      denied("""cd /tmp && python3 -c 'open("src/longrun/y","w")'"""))
check("A6 `tests/` is Nucleous too",
      denied("""python3 -c 'open("tests/y.py","w")'"""))

# ── B · legitimate snippets are unchanged ───────────────────────────────────
check("B1 a snippet that writes nothing is allowed",
      allowed("""python3 -c 'print(1+1)'"""))
check("B2 a Matrix-zone write is allowed",
      allowed("""python3 -c 'open("src/Matrix/y","w")'"""))
check("B3 a /tmp write is allowed",
      allowed("""python3 -c 'open("/tmp/y","w")'"""))
check("B4 a DYNAMIC path stays the documented fail-open limit",
      allowed("""python3 -c 'x = "src/longrun"; open(x, "w")'"""))
check("B5 a script FILE (no -c) is not a snippet to judge",
      allowed("python3 script.py"))
check("B6 a snippet after a `;` is still judged but legit",
      allowed("""python3 -c 'import sys; print(sys.argv)' ; echo ok"""))
check("B7 the reader helper returns the code verbatim",
      mg._inline_python_codes("""python3 -c 'a  =  1'""") == ["a  =  1"])
check("B8 no python command, no codes",
      mg._inline_python_codes("echo hi") == [])

print("\n%d/%d checks passed" % (len(CHECKS) - len(FAILED), len(CHECKS)))
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
