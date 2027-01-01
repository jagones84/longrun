#!/usr/bin/env python3
"""c7688098966c — the severity gate: trivial diffs skip the AI review, doubt goes UP.

WHY (operator order, 2027-01-01 — cut the bureaucracy): every branch used to
receive the same machinery whatever its gravity (three merges in one day for
one UI chip's width; a token-burning livelock queued beside them). The gate
is ONE classifier in `evolution.classify_severity`, stamped by
`evolve.review` on every verdict:

  T1 a presentation-only branch (webui css) reviews as `trivial` and the
     AI reviewer pass is SKIPPED — declared as `ai_skipped`, no findings;
  T2 a machinery-critical branch (src/longrun/core/…) reviews as `severe`
     with the reason named;
  T3 an ordinary src+test branch reviews as `standard`, and its AI pass is
     NOT skipped (in this fixture it fails as data — `ai_error` — which
     proves the pass was attempted, exactly the pre-gate behaviour);
  T4 the classifier's fail-safe rules hold directly: a deleted acceptance
     test, a credential-shaped path (even a .md), >12 files, an empty or
     unreadable diff all classify severe — never trivial.

Deterministic: throwaway repos under /tmp, no server, no network (the T3
reviewer call fails locally as data). Scaffolding follows pin 91c5a0d17e42.
Run: python3 tests/acceptance/c7688098966c_severity_gate_trivial_diffs_skip_the_ai_review_and_severe_diffs_classify_up.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sev-gate-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(TMP, "home")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
for _d in ("data", "home", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import evolution as ev  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _mk_repo(name, mutate):
    """Base commit tagged evo/base-<name>; branch evo/<name> carrying mutate."""
    repo = os.path.join(TMP, name)
    os.makedirs(os.path.join(repo, "src", "longrun", "core"))
    os.makedirs(os.path.join(repo, "src", "longrun", "util"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    os.makedirs(os.path.join(repo, "webui"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/core/x.py", "a=1\n")
    _write(repo, "src/longrun/util/y.py", "b=1\n")
    _write(repo, "tests/acceptance/a.py", "x=1\n")
    _write(repo, "webui/style.css", ".a { color: red; }\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")
    _git(repo, "tag", "evo/base-" + name)
    wt = os.path.join(TMP, name + "-wt")
    r = _git(repo, "worktree", "add", "-q", "-b", "evo/" + name, wt,
             "Experimental-Refactor")
    assert r.returncode == 0, r.stderr
    mutate(wt)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "evo(%s): fixture change" % name)
    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(TMP, "evo-root")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"
    return repo


# ---- T1: trivial — the AI pass is skipped -----------------------------------
_mk_repo("cosmetic", lambda wt: _write(wt, "webui/style.css",
                                       ".a { color: blue; }\n.b { margin: 0; }\n"))
out = ev.review("cosmetic", ai=True, timeout=20)
check("T1.1 the cosmetic branch reviews ok", bool(out.get("ok")), out.get("error"))
check("T1.2 severity is trivial", out.get("severity") == "trivial", out.get("severity"))
check("T1.3 the AI pass is SKIPPED and the skip is declared",
      bool(out.get("ai_skipped")) and "findings" not in out
      and "overview" not in out, out.get("ai_skipped"))

# ---- T2: severe — machinery-critical path ------------------------------------
_mk_repo("corefix", lambda wt: _write(wt, "src/longrun/core/x.py", "a=2\n"))
out = ev.review("corefix", ai=False)
check("T2.1 severity is severe", out.get("severity") == "severe", out.get("severity"))
check("T2.2 the reason names the critical path",
      any("core/x.py" in r for r in out.get("severity_reasons") or []),
      out.get("severity_reasons"))

# ---- T3: standard — the AI pass is NOT skipped --------------------------------
def _std(wt):
    _write(wt, "src/longrun/util/y.py", "b=2\n")
    _write(wt, "tests/acceptance/z.py", "z=1\n")
_mk_repo("ordinary", _std)
out = ev.review("ordinary", ai=True, timeout=20)
check("T3.1 severity is standard", out.get("severity") == "standard", out.get("severity"))
check("T3.2 the AI pass was attempted (error as data, no skip)",
      not out.get("ai_skipped") and (out.get("ai_error") or "findings" in out
                                     or "overview" in out),
      {k: out.get(k) for k in ("ai_skipped", "ai_error")})

# ---- T4: the classifier's fail-safe rules, directly ---------------------------
sev, _ = ev.classify_severity([{"path": "tests/acceptance/a.py", "add": 0, "del": 40}], [])
check("T4.1 a deleted/emptied acceptance test is severe", sev == "severe", sev)
sev, _ = ev.classify_severity([{"path": "docs/secret_notes.md", "add": 3, "del": 0}], [])
check("T4.2 a credential-shaped path is severe even as docs", sev == "severe", sev)
sev, _ = ev.classify_severity(
    [{"path": "webui/f%02d.css" % i, "add": 1, "del": 0} for i in range(13)], [])
check("T4.3 >12 files is severe even if all cosmetic", sev == "severe", sev)
sev, _ = ev.classify_severity([], [])
check("T4.4 an empty diff is severe, never trivial", sev == "severe", sev)
sev, _ = ev.classify_severity(None, None)
check("T4.5 an unreadable diff is severe, never trivial", sev == "severe", sev)
sev, _ = ev.classify_severity([{"path": "webui/style.css", "add": 500, "del": 0}], [])
check("T4.6 a large cosmetic diff is NOT trivial", sev != "trivial", sev)

print("c7688098966c: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
