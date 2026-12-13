#!/usr/bin/env python3
"""b0be5fe0835e — the job thread renders because every helper it uses is imported

WHY (the measurement): an operator's job-chip click left the panel on 'loading J124...'
for 12 s while GET /api/jobs/J124 answered 200 with the full record — a crash inside
_showJobThread AFTER its await, of the class 'helper used but not imported'. That class
compiles fine and fails only at click time.

Measured on this tree (2026-12-08): NOT REPRODUCIBLE — 13-plan-goal.js:19 already
imports esc (its single home, 19-knowledge-docs.js:659) and a full scan of
_showJobThread's free identifiers finds every one imported, local or a browser global.
The pin below locks the INVARIANT: any future used-but-not-imported helper turns this
red instead of hanging the panel.

Run: python3 tests/acceptance/b0be5fe0835e_the_job_thread_renders_because_every_helper_it_uses_is_imported.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


P = os.path.join(REPO, "webui", "assets", "app", "13-plan-goal.js")
with open(P, encoding="utf-8") as fh:
    SRC = fh.read()

_G = ("Object Array String Number Boolean Math JSON Date Promise Set Map "
      "encodeURIComponent decodeURIComponent setTimeout setInterval clearTimeout "
      "clearInterval requestAnimationFrame cancelAnimationFrame localStorage "
      "sessionStorage navigator location history document window fetch FormData "
      "File FileReader Blob URL URLSearchParams console confirm alert atob btoa "
      "postMessage getComputedStyle CustomEvent Event EventSource AbortController "
      "structuredClone Intl Symbol Reflect Proxy WeakMap WeakSet RegExp Function "
      "Error TypeError parseInt parseFloat isNaN queueMicrotask globalThis undefined")
GLOBALS = set(_G.split())

imports = set()
for m in re.finditer(r"import [{]([^}]*)[}] from", SRC):
    for piece in m.group(1).split(","):
        piece = piece.strip()
        if piece:
            imports.add(piece.split(" as ")[0].strip())

locals_defs = set()
for m in re.finditer(r"(?:^|\n)[ \t]*(?:async )?function ([A-Za-z_$][A-Za-z0-9_$]*)", SRC):
    locals_defs.add(m.group(1))
for m in re.finditer(r"(?:^|\n)[ \t]*(?:const|let|var) ([A-Za-z_$][A-Za-z0-9_$]*) =", SRC):
    locals_defs.add(m.group(1))

i = SRC.find("async function _showJobThread")
j = SRC.find("async function _showJobDetail", i)
seg = SRC[i:j if j > 0 else i + 6000]


def _strip_strings(s):
    """Blank the BODY of string / template literals so a word inside a message is
    never read as a call. A literal is DATA, not code; a template literal's
    `${...}` interpolations ARE code, so they are kept.

    2026-12-13: `13-plan-goal.js:1196` builds the human label `" subjob(s): "`.
    Its `subjob(` matched the call regex in `_free()` and turned B1 red for a
    STRING, not a missing helper. Fix the reader, not the message."""
    def repl(m):
        t = m.group(0)
        if t[0] == "`":
            return "\n".join(x.group(1) for x in re.finditer(r"\$\{([^{}]*)\}", t))
        return t[0] * 2
    return re.sub(r"`(?:\\.|\$\{[^{}]*\}|[^`\\])*`|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'",
                  repl, s)


def _free(segment):
    out = set()
    for m in re.finditer(r"(?<![A-Za-z0-9_$.])([A-Za-z_$][A-Za-z0-9_$]*)[(]",
                         _strip_strings(segment)):
        n = m.group(1)
        if n in GLOBALS or n in imports or n in locals_defs or n in ("async", "var"):
            continue
        out.add(n)
    return out


check("A1 _showJobThread is locatable", i >= 0)
check("A2 esc is IMPORTED, never a local second definition",
      "esc" in imports and not re.search(r"(?:function|const|let) esc[ =(]", SRC),
      "esc imported" if "esc" in imports else "esc NOT imported")
check("A3 _showJobThread uses esc", seg.count("esc(") > 0,
      str(seg.count("esc(")) + " calls")
check("A4 api is imported (the fetch of /api/jobs/<id>)", "api" in imports)

free = _free(seg)
check("B1 every called identifier in _showJobThread resolves",
      not free, str(sorted(free)) if free else "all resolve")

i2 = SRC.find("async function _showJobDetail", i)
j2 = SRC.find("\nfunction ", i2)
seg2 = SRC[i2:j2 if j2 > 0 else i2 + 4000]
free2 = _free(seg2)
check("C1 _showJobDetail exists (kept: the todo-row bridge calls it)", i2 >= 0)
check("C2 every identifier in _showJobDetail resolves too",
      not free2, str(sorted(free2)) if free2 else "all resolve")

print("---")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
