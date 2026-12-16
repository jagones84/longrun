#!/usr/bin/env python3
"""1e28c607ade7 — full-spectrum AI review: prompt breadth, docs-only no-test-touch, rule/AI dedupe, removed lines visible.

WHY: the AI review was security/correctness-only in wording, a docs-only commit
drew a spurious "source changed but no test file was touched" finding, an AI
finding duplicating a rule finding appeared twice in the merged output, and
the reviewer never saw REMOVED lines (a deleted guard was invisible).

Run: python3 tests/acceptance/1e28c607ade7_full_spectrum_ai_review_prompt_docs_dedupe_removed_lines.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-fullrev-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit as G  # noqa: E402
from longrun.util import improve as IMP  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def sh(*argv, cwd):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


def write(root, name, text):
    full = os.path.join(root, name)
    os.makedirs(os.path.dirname(full) or root, exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


def mkrepo(name):
    ws = os.path.join(TMP, name)
    os.makedirs(ws)
    sh("init", "-q", "-b", "main", cwd=ws)
    sh("config", "user.email", "t@example.com", cwd=ws)
    sh("config", "user.name", "t", cwd=ws)
    sh("config", "commit.gpgsign", "false", cwd=ws)
    return ws


def commit_all(ws, msg):
    sh("add", "-A", cwd=ws)
    sh("commit", "-qm", msg, cwd=ws)
    return sh("rev-parse", "HEAD", cwd=ws).stdout.strip()


# --- 1. prompt breadth -------------------------------------------------------
low = G._REVIEW_SYSTEM.lower()
for kw in ("correctness", "security", "architecture", "test", "documentation",
           "performance", "maintainability", "dead code"):
    check("prompt: system prompt covers %s" % kw, kw in low)
check("prompt: original JSON schema wording kept",
      '"focus_areas"' in G._REVIEW_SYSTEM and "severity" in G._REVIEW_SYSTEM)

# --- 2. no-test-touch: docs-only vs source-only ------------------------------
ws = mkrepo("docs")
write(ws, "app.py", "X = 1\n")
write(ws, "README.md", "# hi\n")
c0 = commit_all(ws, "base")
write(ws, "README.md", "# hi\nmore docs\n")
write(ws, "docs/guide.md", "guide\n")
c_docs = commit_all(ws, "docs only")
r_docs = G.review(ws, [c_docs])
check("no-test-touch: docs-only commit produces NO no-test-touch finding",
      not any(f.get("rule") == "no-test-touch" for f in r_docs.get("findings") or []),
      str(r_docs.get("findings")))
write(ws, "app.py", "X = 2\n")
c_src = commit_all(ws, "source only")
r_src = G.review(ws, [c_src])
check("no-test-touch: source-only commit without tests DOES produce the finding",
      any(f.get("rule") == "no-test-touch" for f in r_src.get("findings") or []),
      str(r_src.get("findings")))

# --- 3. dedupe rule vs AI -----------------------------------------------------
ws2 = mkrepo("dedupe")
write(ws2, "app.py", "X = 1\n")
commit_all(ws2, "base")
write(ws2, "app.py", "X = 1\n# TODO rotate this\n")
c_todo = commit_all(ws2, "todo")
rule_msg = None
for f in G.review(ws2, [c_todo]).get("findings") or []:
    if f.get("rule") == "todo-fixme":
        rule_msg = f["message"]
check("dedupe setup: rule engine emits the TODO finding", bool(rule_msg), str(rule_msg))
FAKE = {"overview": "o", "focus_areas": [{"name": "Quality", "findings": [
    {"severity": "suggestion", "path": "app.py", "line": 2,
     "message": (rule_msg or "").capitalize() + "!",
     "suggestion": "do it", "snippet": "# TODO rotate this"},
    {"severity": "warning", "path": "app.py", "line": 2,
     "message": "a genuinely different ai finding", "suggestion": "fix", "snippet": "x"},
]}]}
_orig = IMP.single_shot
IMP.single_shot = lambda *a, **k: (json.dumps(FAKE), "fake-model")
try:
    ai = G.review_ai(ws2, [c_todo])
finally:
    IMP.single_shot = _orig
import re as _re


def _norm(m):
    return _re.sub(r"[^a-z0-9]+", " ", (m or "").lower()).strip()


dups = [f for f in (ai.get("findings") or []) if _norm(f.get("message")) == _norm(rule_msg)]
check("dedupe: AI duplicate of a rule finding appears ONCE (the rule one)",
      len(dups) == 1 and dups[0].get("source") == "rule", str(dups))
check("dedupe: a different AI finding is kept",
      any(f.get("source") == "ai" and "different ai" in (f.get("message") or "")
          for f in (ai.get("findings") or [])))

# --- 4. removed lines in the prompt -------------------------------------------
ws3 = mkrepo("removed")
write(ws3, "app.py", "def f(x):\n    if x is None:\n        raise ValueError('guard')\n    return x\n")
commit_all(ws3, "base")
write(ws3, "app.py", "def f(x):\n    return x\n")
c_rem = commit_all(ws3, "drop guard")
captured = {}


def _capture(*a, **k):
    msgs = a[0] if a else []
    captured["prompt"] = "\n".join(m.get("content", "") for m in msgs if isinstance(m, dict))
    return (json.dumps({"overview": "o", "focus_areas": []}), "fake-model")


IMP.single_shot = _capture
try:
    G.review_ai(ws3, [c_rem])
finally:
    IMP.single_shot = _orig
p = captured.get("prompt") or ""
check("removed: prompt contains a removed-lines section", "removed" in p.lower(), p[:400])
check("removed: prompt shows the removal count for the file",
      "app.py" in p and ("-2" in p or "2 removed" in p.lower() or "removed: 2" in p.lower()), p[:600])
check("removed: prompt samples the actual removed guard line",
      "raise ValueError" in p, p[:800])

failed = [i for i, ok in enumerate(results) if not ok]
print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
sys.exit(1 if failed else 0)
