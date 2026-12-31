#!/usr/bin/env python3
"""31b63c922371 — the skill-stale check ignores TEMPLATED / elision paths, never flags a pattern.

`harness/skills_maintenance.audit` reports a backticked path that does not exist
under the repo (a skill that points at a moved file). But a skill that forbids
absolute paths NAMES their shape — the tracked `repo-orientation` skill says
``never emit `~/...`, `Z:\\...`, or `/home/...` `` — and a glob example like
`skills/*/*/SKILL.md` is a pattern, not a file. Both were read as real paths, so
`forge.py skills stale` reported `repo-orientation` stale forever (measured
2026-12-02). This mirrors the rules doctor's d1ec75a9d611 exclusion of glob/placeholder
markers.

Contract pinned here:
  * a templated token (`...`, `<`, `>`, `*`) is NEVER a path finding;
  * a REAL dead path is still flagged (the check did not go blind);
  * a REAL existing path is not flagged;
  * the shipped `skills/` tree now audits clean (repo-orientation not stale).

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/31b63c922371_skill_stale_templated.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness import skills_maintenance as SM  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _paths(text):
    return [f["value"] for f in SM.audit(text, repo_root=REPO, names=set())["findings"]
            if f.get("kind") == "path"]


# ---- A) templated / elision tokens are NOT paths ----------------------------
for tok, why in [
    ("/home/...", "an elision example in a 'never use absolute paths' rule"),
    ("~/...", "a home elision"),
    ("skills/*/*/SKILL.md", "a glob example"),
    ("<repo>/AGENTS.md", "an angle-bracket placeholder"),
]:
    _t = "Never emit `%s` — this skill is clone-portable." % tok
    check("A not a path: %s (%s)" % (tok, why), _paths(_t) == [], _paths(_t))

# ---- B) a REAL dead path is STILL flagged (the check is not blind) -----------
_t = "See `src/longrun/gone_and_removed.py` for the old module."
check("B a real dead repo path is flagged", _paths(_t) == ["src/longrun/gone_and_removed.py"], _paths(_t))
_t2 = "Read `%s` first." % os.path.join(REPO, "definitely/not/here/real_file.py")
check("B2 a real missing absolute path is flagged",
      _paths(_t2) == [os.path.join(REPO, "definitely/not/here/real_file.py")], _paths(_t2))
# B3 (20261229-2352): a >120-char dead absolute path must still be flagged in
# ANY checkout length — the old 120-char token cap blinded long-path worktrees.
_long = os.path.join(REPO, "definitely/not/here/" + "x"*80 + "/real_file.py")
check("B3 a >120-char dead absolute path is flagged", _paths("Read `%s` first." % _long) == [_long],
      _paths("Read `%s` first." % _long))

# ---- C) a REAL existing path is not flagged ---------------------------------
_t3 = "The CLI lives in `src/longrun/core/forge.py`."
check("C an existing repo path is clean", _paths(_t3) == [], _paths(_t3))

# ---- D) the shipped skills/ tree audits clean now ---------------------------
_res = SM.maintain(os.path.join(REPO, "skills"), repo=REPO)
check("D the shipped skills tree has no stale finding",
      _res.get("stale") == [], _res.get("stale"))
# and repo-orientation reports zero findings
_ro = [s for s in (_res.get("skills") or []) if "repo-orientation" in str(s.get("skill") or "")]
check("D2 repo-orientation reports zero findings",
      bool(_ro) and _ro[0].get("findings") == 0, _ro[:1])

# ---- E) source lock: the guard is present --------------------------------
_SRC = open(os.path.join(REPO, "src/longrun/harness/skills_maintenance.py"), encoding="utf-8").read()
check("E the templated-path guard exists (31b63c922371)",
      'any(ch in tok for ch in "<>*") or "..." in tok' in _SRC)

print("\n%d/%d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
