#!/usr/bin/env python3
"""b73bd69f769a — a preview conflict confined to the GENERATED arch docs merges.

WHY (autodebug 20261231-1235, a REGRESSION of the FIXED 20261229-2050): the
`merge-tree` dry-run gate refused BEFORE anything ran whenever the ONLY
conflicted paths were the generated arch docs (`docs/ARCHITECTURE.md` +
`docs/diagrams/*`, differing by the `arch-stamp` line and the inventory body),
so the marker-healing fix (dea1598e) could never help: it heals AFTER a merge.
Measured 3x in one day (evo/subagent-goal, evo/batch-subagent-goal-mode,
evo/resume-parked-child-goal-mode): every merge cost an extra agent turn
(`git merge` into the branch + `scripts/arch_inventory.py` regenerate).

The preview now tolerates a conflict ONLY when every conflicted path is in the
generator's own file list (`config/docs.yaml` arch_staleness.files, the SSOT
`scripts/arch_inventory.py` heals from) and the SELF target ships the pair; the
merge then proceeds and the existing `_run_arch_sync` step heals + regenerates
the docs INTO the merge commit. Any other conflicted path still refuses with
the unchanged message.

Behavioural, throwaway repos with a fixture generator mirroring the real one's
contract (heal conflict markers, rewrite the stamped doc set from the tree):
  A  docs-only conflict (trunk moved: stamp + inventory body) -> the merge
     SUCCEEDS, HEAD is a 2-parent merge commit carrying the REGENERATED docs
     (merged pin count, one stamp, no markers), clean tree, verdict names the
     healed conflicts;
  B  a real source conflict (notes.txt) plus the docs conflict -> still refuses,
     naming notes.txt, tree untouched, no MERGE_HEAD;
  C  a GENERIC target with the same docs-only conflict still refuses (the
     generator never runs for a generic target, so nothing may be tolerated).

No model, no network, no server. Run:
  python3 tests/acceptance/b73bd69f769a_evolve_merge_preview_tolerates_a_conflict_confined_to_the_generated_arch_docs_and_regenerates_them_in_the_merge_commit.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="arch-preview-")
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
          + ((" :: " + str(detail)[:400]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv),
                          capture_output=True, text=True)


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


# The fixture generator mirrors the REAL contract: heal the conflict markers the
# merge left, then rewrite the stamped doc set from the tree (stamp = this HEAD,
# like the shipped script, so two sides ALWAYS differ on the stamp line).
FIXTURE_GEN = '''#!/usr/bin/env python3
import glob
import os
import re
import subprocess

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ("docs/ARCHITECTURE.md",
         "docs/diagrams/longrun-architecture-inventory.html")
STAMP = re.compile(r"arch-stamp:\\s*commit=[0-9a-fA-F]+\\s+date=\\d{4}-\\d{2}-\\d{2}")


def collapse(text):
    out, state = [], None
    for line in text.splitlines(keepends=True):
        if state is None and line.startswith("<<<<<<<"):
            state = "ours"
            continue
        if state == "ours" and line.rstrip() == "=======":
            state = "theirs"
            continue
        if state is not None and line.startswith(">>>>>>>"):
            state = None
            continue
        if state == "theirs":
            continue
        out.append(line)
    return "".join(out)


pins = sorted(os.path.basename(p) for p in
              glob.glob(os.path.join(root, "tests", "acceptance", "*.py")))
sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                     capture_output=True, text=True).stdout.strip()
for rel in FILES:
    path = os.path.join(root, rel)
    text = collapse(open(path, encoding="utf-8").read())
    text = STAMP.sub("arch-stamp: commit=%s date=2026-12-31" % sha, text, count=1)
    text = re.sub(r"pins=\\d+:[^<\\n]*", "pins=%d: %s" % (len(pins), " ".join(pins)),
                  text, count=1)
    open(path, "w", encoding="utf-8").write(text)
'''

DOCS_YAML = """arch_staleness:
  threshold_commits: 20
  files:
    - docs/ARCHITECTURE.md
    - docs/diagrams/longrun-architecture-inventory.html
"""

MD_TMPL = ("<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->\n"
           "# fixture arch\n\npins=1: a.py\n")
HTML_TMPL = ("<!DOCTYPE html>\n"
             "<!-- arch-stamp: commit=aaaa111 date=2026-01-01 -->\n"
             "<html><p>pins=1: a.py</p></html>\n")


def _mk_repo(name):
    """A fixture SELF repo with a stale-but-valid stamped arch doc set."""
    repo = os.path.join(TMP, name)
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/m.py", "v=1\n")
    _write(repo, "tests/battery.sh", 'NON_TESTS=""\nSLOW_TESTS=""\n')
    _write(repo, "tests/acceptance/a.py", "x=1\n")
    _write(repo, "scripts/arch_inventory.py", FIXTURE_GEN)
    _write(repo, "config/docs.yaml", DOCS_YAML)
    _write(repo, "docs/ARCHITECTURE.md", MD_TMPL)
    _write(repo, "docs/diagrams/longrun-architecture-inventory.html", HTML_TMPL)
    _write(repo, "notes.txt", "line1\nline3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")
    return repo


def _branch(repo, name, mutate):
    wt = os.path.join(TMP, name + "-wt")
    r = _git(repo, "worktree", "add", "-q", "-b", "evo/" + name, wt,
             "Experimental-Refactor")
    assert r.returncode == 0, r.stderr
    mutate(wt)
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "evo(%s): fixture change" % name)
    return wt


def _regen(wt):
    p = subprocess.run([sys.executable, os.path.join("scripts", "arch_inventory.py")],
                       cwd=wt, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr


def _env(repo):
    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(TMP, "evo-root")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"


def _head(repo):
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _clean(repo):
    return _git(repo, "status", "--porcelain").stdout.strip() == ""


def _merge_head(repo):
    return _git(repo, "rev-parse", "--verify", "--quiet",
                "MERGE_HEAD").returncode == 0


def _show(repo, spec):
    return _git(repo, "show", spec).stdout


# ---- A: the docs-only conflict merges and lands REGENERATED docs ------------
repo = _mk_repo("happy")


def _branch_pin(wt):
    _write(wt, "tests/acceptance/b.py", "y=1\n")
    _regen(wt)


_branch(repo, "archclash", _branch_pin)
# trunk moves: a different pin, and its own regeneration -> stamp + body differ
_write(repo, "tests/acceptance/c.py", "z=1\n")
_regen(repo)
_git(repo, "add", "-A")
_git(repo, "commit", "-qm", "trunk pin + regenerate")
_env(repo)
out = ev.merge("archclash")
check("A1 a docs-only preview conflict merges ok", bool(out.get("ok")), out)
check("A2 the verdict names the healed conflicts and the arch sync",
      sorted(out.get("healed_conflicts") or []) ==
      ["docs/ARCHITECTURE.md",
       "docs/diagrams/longrun-architecture-inventory.html"]
      and bool(out.get("arch_sync")), out)
_doc = _show(repo, "HEAD:docs/ARCHITECTURE.md")
_html = _show(repo, "HEAD:docs/diagrams/longrun-architecture-inventory.html")
check("A3 the merged ARCHITECTURE.md is REGENERATED from the merged tree",
      "pins=3" in _doc and "b.py" in _doc and "c.py" in _doc, _doc)
check("A4 the merged inventory html carries the same regeneration",
      "pins=3" in _html and "b.py" in _html and "c.py" in _html, _html)
check("A5 exactly one fresh stamp per doc, no conflict markers anywhere",
      _doc.count("arch-stamp:") == 1 and _html.count("arch-stamp:") == 1
      and not any(m in _doc + _html
                  for m in ("<<<<<<<", ">>>>>>>", "\n=======\n")), _doc[:400])
# 2026-12-31 (autodebug 20261231-1705): `merge` now lands the arch re-stamp as a
# follow-up commit on the target branch, so THE MERGE COMMIT is found by
# ancestry (`--merges`) rather than assumed to be HEAD.
_merge_sha = _git(repo, "rev-list", "--merges", "-1", "HEAD").stdout.strip()
_parents = _git(repo, "log", "-1", "--format=%P", _merge_sha).stdout.split()
_subject = _git(repo, "log", "-1", "--format=%s", _merge_sha).stdout.strip()
check("A6 the merge is a real 2-parent merge commit with the merge message",
      len(_parents) == 2
      and _subject.startswith("merge(evo): integrate archclash"), _subject)
_diff = _git(repo, "diff", _parents[0], _merge_sha, "--", "docs").stdout
check("A7 the regenerated docs are IN the merge commit (no follow-up turn)",
      "pins=3" in _diff, _diff[:400])
check("A8 the branch pin landed, tree clean, no merge left open",
      "y=1" in _show(repo, "HEAD:tests/acceptance/b.py")
      and _clean(repo) and not _merge_head(repo))

# ---- B: a real source conflict still refuses, naming that file --------------
repo = _mk_repo("clash")


def _branch_clash(wt):
    _write(wt, "notes.txt", "line1\nBRANCH\nline3\n")
    _regen(wt)


_branch(repo, "archsrcclash", _branch_clash)
_write(repo, "notes.txt", "line1\nTRUNK\nline3\n")
_regen(repo)
_git(repo, "add", "-A")
_git(repo, "commit", "-qm", "trunk notes + regenerate")
_env(repo)
_head0 = _head(repo)
out = ev.merge("archsrcclash")
check("B1 a source conflict is still refused by the preview",
      out.get("ok") is False
      and "merge preview (merge-tree dry-run) predicts a conflict in:"
      in str(out.get("error") or "")
      and "nothing attempted, tree untouched" in str(out.get("error") or ""),
      out.get("error"))
check("B2 the refusal names the real source file, not only the generated docs",
      "notes.txt" in (out.get("conflicts") or []), out.get("conflicts"))
check("B3 nothing attempted: HEAD/tree untouched, no MERGE_HEAD",
      _head(repo) == _head0 and _clean(repo) and not _merge_head(repo)
      and open(os.path.join(repo, "notes.txt"), encoding="utf-8").read()
      == "line1\nTRUNK\nline3\n")

# ---- C: a GENERIC target never tolerates (its generator never runs) ---------
repo = _mk_repo("generic")
_branch(repo, "archgeneric", _branch_pin)
_write(repo, "tests/acceptance/c.py", "z=1\n")
_regen(repo)
_git(repo, "add", "-A")
_git(repo, "commit", "-qm", "trunk pin + regenerate")
_env(repo)
_head0 = _head(repo)
out = ev.merge("archgeneric", self_flag=False, repo=repo)
check("C1 a generic target still refuses the docs-only preview conflict",
      out.get("ok") is False
      and "merge preview (merge-tree dry-run) predicts a conflict in:"
      in str(out.get("error") or "")
      and all(p in (out.get("conflicts") or [])
              for p in ("docs/ARCHITECTURE.md",
                        "docs/diagrams/longrun-architecture-inventory.html")),
      out)
check("C2 nothing attempted on the generic target either",
      _head(repo) == _head0 and _clean(repo) and not _merge_head(repo))

# ---- D: the tolerated set is the generator's OWN list, honoured as given -------
_cfgdir = os.path.join(TMP, "cfgprobe")

def _paths_for(yaml_text):
    os.makedirs(os.path.join(_cfgdir, "config"), exist_ok=True)
    p = os.path.join(_cfgdir, "config", "docs.yaml")
    if yaml_text is None:
        if os.path.exists(p):
            os.remove(p)
    else:
        with open(p, "w", encoding="utf-8") as f:
            f.write(yaml_text)
    os.environ["LONGRUN_EVO_REPO"] = _cfgdir
    try:
        return ev._arch_generated_paths()
    finally:
        os.environ["LONGRUN_EVO_REPO"] = os.path.join(TMP, "happy")


_real = os.environ.get("LONGRUN_EVO_REPO")
os.environ["LONGRUN_EVO_REPO"] = REPO
try:
    _shipped = ev._arch_generated_paths()
finally:
    if _real:
        os.environ["LONGRUN_EVO_REPO"] = _real
with open(os.path.join(REPO, "config", "docs.yaml"), encoding="utf-8") as _f:
    import yaml as _yaml
    _cfg_files = tuple((_yaml.safe_load(_f) or {})["arch_staleness"]["files"])
check("D1 the tolerated set IS the generator's own config/docs.yaml list",
      _shipped == _cfg_files and len(_shipped) == 6, _shipped)
check("D2 an EXPLICIT empty list tolerates nothing (no silent widening)",
      _paths_for("arch_staleness:\n  files: []\n") == ())
check("D3 a malformed files value falls back to the shipped tuple",
      _paths_for("arch_staleness:\n  files: not-a-list\n")
      == ev._ARCH_DERIVED_FALLBACK)
check("D4 a missing config falls back to the shipped tuple",
      _paths_for(None) == ev._ARCH_DERIVED_FALLBACK)
check("D5 entries are normalised and unsafe paths dropped",
      _paths_for("arch_staleness:\n  files:\n    - ./docs/A.md\n    - /etc/passwd\n"
                 "    - ../escape.md\n    - docs/B.md\n    - 7\n")
      == ("docs/A.md", "docs/B.md"))

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
