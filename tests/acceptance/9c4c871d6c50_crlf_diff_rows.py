#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a diff row must describe THE FILE IT NAMES (an EOL-only change is a change).) — pins wording/structure/call-shape in core, tools; drift reddens it with the behaviour intact
"""9c4c871d6c50 — a diff row must describe THE FILE IT NAMES (an EOL-only change is a change).

Operator: *"nel diff panel su qualsiasi file clicco si apre sempre lo stesso porca
miseria"*. The `src/Matrix` checkout had every file converted CRLF → LF, so each file
was a real +1 −1 change; but the pipeline normalised newlines three times —
`repogit._run(text=True)`, `open()` in text mode, and `str.splitlines()` — so every
file compared equal and the panel showed the same "unchanged first line" for all.

Pins:
  * `repogit._run_raw` / `_blob` / `_read` keep `\\r` (the git and disk readers);
  * `edits._lines` splits on `\\n` only and shows `\\r` as `␍`;
  * behaviour: a CRLF → LF file diffs as `add=1 del=1` with a `chg` row;
  * two different files never render the same rows (the operator's symptom).

Deterministic, no server, no network.
Run: python3 tests/acceptance/9c4c871d6c50_crlf_diff_rows.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1328-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G          # noqa: E402
from longrun.tools import edits as E           # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def sh(*argv, cwd):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


# --- 1. the source pins: one byte-faithful reader, one aligner -------------------
src = open(os.path.join(REPO, "src", "longrun", "core", "repogit.py"), encoding="utf-8").read()
check("repogit: `_run_raw` exists (git decoded without newline translation)",
      "def _run_raw(repo, argv):" in src)
check("repogit: the blob reader keeps every byte",
      'return _run_raw(repo, ["show", spec])' in src)
check("repogit: the worktree reader opens with newline=\"\"",
      'errors="replace", newline=""' in src)
esrc = open(os.path.join(REPO, "src", "longrun", "tools", "edits.py"), encoding="utf-8").read()
check("edits: lines split on \\n only", 'text.split("\\n")' in esrc)
check("edits: a carriage return is visible", '"\\u240d"' in esrc)

# --- 2. the aligner keeps an EOL-only change -------------------------------------
rows = E.rows('alpha\r\nbeta\r\n', "alpha\nbeta\n")
kinds = [r["t"] for r in rows]
check("aligner: a CRLF -> LF change is not 'identical'",
      kinds.count("ctx") == 0 and kinds.count("chg") == 2, str(kinds))
check("aligner: the left side shows the carriage return",
      all((r["l"] or "").endswith("\u240d") for r in rows if r["t"] == "chg"))

# --- 3. the git panel: each file answers ITS OWN rows ----------------------------
repo = os.path.join(TMP, "repo")
os.makedirs(repo, exist_ok=True)
sh("init", "-q", "-b", "main", cwd=repo)
sh("config", "user.email", "9c4c871d6c50@example.com", cwd=repo)
sh("config", "user.name", "9c4c871d6c50", cwd=repo)
sh("config", "commit.gpgsign", "false", cwd=repo)
with open(os.path.join(repo, "one.py"), "wb") as f:
    f.write(b'"""One package."""\r\n\r\nX = 1\r\n')
with open(os.path.join(repo, "two.py"), "wb") as f:
    f.write(b'"""Two package."""\r\n\r\nY = 2\r\n')
sh("add", "-A", cwd=repo)
sh("commit", "-qm", "crlf baseline", cwd=repo)
# the SAME text, LF only: an EOL-only change on both files
with open(os.path.join(repo, "one.py"), "wb") as f:
    f.write(b'"""One package."""\n\nX = 1\n')
with open(os.path.join(repo, "two.py"), "wb") as f:
    f.write(b'"""Two package."""\n\nY = 2\n')

numstat = sh("diff", "--numstat", cwd=repo).stdout.strip()
check("scene: git itself reports a change per file (the operator's real case)",
      "\tone.py" in numstat and "\ttwo.py" in numstat
      and not any(ln.startswith("0\t0\t") for ln in numstat.splitlines()),
      numstat.replace("\n", " | "))

d1 = G.diff(repo, "one.py")
d2 = G.diff(repo, "two.py")
check("diff: one.py is a real change (every line rewritten)",
      (d1.get("add") or 0) >= 2 and (d1.get("del") or 0) >= 2
      and any(r["t"] == "chg" for r in d1.get("rows") or []),
      "add=%s del=%s" % (d1.get("add"), d1.get("del")))
check("diff: two.py is a real change (every line rewritten)",
      (d2.get("add") or 0) >= 2 and (d2.get("del") or 0) >= 2
      and any(r["t"] == "chg" for r in d2.get("rows") or []),
      "add=%s del=%s" % (d2.get("add"), d2.get("del")))
texts1 = [(r["l"], r["r"]) for r in d1.get("rows") or []]
texts2 = [(r["l"], r["r"]) for r in d2.get("rows") or []]
check("diff: two different files never render the same rows", texts1 != texts2,
      "%s vs %s" % (str(texts1)[:80], str(texts2)[:80]))
check("diff: one.py names its own line, not another file's",
      any("One package" in (l or "") for l, _r in texts1)
      and not any("Two package" in (l or "") for l, _r in texts1), str(texts1)[:120])

# A file whose content really changed keeps the normal path.
with open(os.path.join(repo, "two.py"), "wb") as f:
    f.write(b'"""Two package."""\n\nY = 3\nZ = 4\n')
d3 = G.diff(repo, "two.py")
check("diff: a content change still yields rows", (d3.get("add") or 0) >= 1 and d3.get("rows"),
      "add=%s rows=%s" % (d3.get("add"), len(d3.get("rows") or [])))

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
