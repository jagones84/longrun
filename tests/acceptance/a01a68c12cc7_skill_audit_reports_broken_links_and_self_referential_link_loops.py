#!/usr/bin/env python3
"""a01a68c12cc7 — skills.audit reports broken symlinks and self-referential loops.

Defect (2027-01-01, autodebug 20270101-1830): a self-referential symlink inside
the skill library (`skills/ops/trae_sessions_longrun/trae_sessions_longrun ->
.../trae_sessions_longrun`) made `find -L skills` report a filesystem loop and
inflated a recursive glob from 460 to 508 SKILL.md, while `skills.audit`
(a 2-level `list_skills`) declared the library healthy. Six dead symlinks to
retired skills were likewise invisible.

Class fix pinned here: `audit_skills()` reports `broken_links` and
`link_loops` (library-relative paths, read-only, fail-open) WITHOUT changing
`count` (still `len(list_skills())`). Behavioural pin: it builds temporary
libraries and runs the real audit code — no source-text freezing.

Run: python3 tests/acceptance/a01a68c12cc7_skill_audit_reports_broken_links_and_self_referential_link_loops.py
"""
import atexit
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def _repo(start):
    p = start
    while True:
        if os.path.isdir(os.path.join(p, "src", "longrun")):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            raise SystemExit("repository root not found from %s" % start)
        p = parent


REPO = _repo(HERE)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import skills  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


_TMP = tempfile.mkdtemp(prefix="a01a68c12cc7-")
atexit.register(lambda: shutil.rmtree(_TMP, ignore_errors=True))

SKILL_MD = ("---\nname: %s\ndescription: a skill used by the link-health pin\n"
            "trigger: when the link-health pin runs\n---\n\nDoes a thing.\n")


def _write_skill(root, rel, name):
    d = os.path.join(root, rel)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(SKILL_MD % name)
    return d


def _link(src, dst):
    os.symlink(src, dst)


def _audit(root):
    """Run the real audit against a temporary library, fully isolated."""
    old_dir = skills.SKILLS_DIR
    old_matrix = skills._matrix_skills_dir
    old_cache = dict(skills._cache)
    try:
        skills.SKILLS_DIR = root
        skills._matrix_skills_dir = lambda: ""
        skills._cache.update(sig=None, skills=[], bodies={})
        return skills.audit_skills()
    finally:
        skills.SKILLS_DIR = old_dir
        skills._matrix_skills_dir = old_matrix
        skills._cache.clear()
        skills._cache.update(old_cache)


def _norm(paths):
    return sorted(str(p).replace(os.sep, "/") for p in (paths or []))


# ---- A: a library with a self-referential loop and a broken link ------------
lib = os.path.join(_TMP, "lib-bad", "skills")
os.makedirs(os.path.join(lib, "core"))
_write_skill(lib, os.path.join("core", "good"), "good")
loopy = _write_skill(lib, os.path.join("core", "loopy"), "loopy")
ext = os.path.join(_TMP, "external", "real-skill")
_write_skill(_TMP, os.path.join("external", "real-skill"), "linked")
try:
    # (a) self-referential: the link inside loopy/ points at its own parent dir
    _link(loopy, os.path.join(loopy, "loopy"))
    # healthy link: a skill dir symlinked from outside the library
    _link(ext, os.path.join(lib, "core", "linked"))
    # (b) broken link: target does not exist
    _link(os.path.join(_TMP, "no-such-target"), os.path.join(lib, "core", "broken"))
    links_ok = True
except OSError as e:  # symlink unavailable on this platform
    links_ok = False
    check("A0 symlinks can be created", False, e)

if links_ok:
    rep = _audit(lib)
    check("A1 audit reports broken_links as a list",
          isinstance(rep.get("broken_links"), list), repr(rep.get("broken_links")))
    check("A2 audit reports link_loops as a list",
          isinstance(rep.get("link_loops"), list), repr(rep.get("link_loops")))
    check("A3 the broken link is reported (library-relative)",
          _norm(rep.get("broken_links")) == ["core/broken"],
          repr(rep.get("broken_links")))
    check("A4 the self-referential link is reported as a loop",
          _norm(rep.get("link_loops")) == ["core/loopy/loopy"],
          repr(rep.get("link_loops")))
    check("A5 the healthy external link is in neither list",
          "core/linked" not in _norm(rep.get("broken_links"))
          and "core/linked" not in _norm(rep.get("link_loops")),
          repr((rep.get("broken_links"), rep.get("link_loops"))))
    check("A6 count is still len(list_skills()) for this library",
          rep.get("count") == 3, repr(rep.get("count")))

# ---- B: a healthy library reports empty lists -------------------------------
lib2 = os.path.join(_TMP, "lib-good", "skills")
os.makedirs(os.path.join(lib2, "core"))
_write_skill(lib2, os.path.join("core", "good"), "good")
try:
    _link(ext, os.path.join(lib2, "core", "linked"))
    rep2 = _audit(lib2)
    check("B1 healthy library: broken_links is empty",
          rep2.get("broken_links") == [], repr(rep2.get("broken_links")))
    check("B2 healthy library: link_loops is empty",
          rep2.get("link_loops") == [], repr(rep2.get("link_loops")))
    check("B3 healthy library: count counts both selectable skills",
          rep2.get("count") == 2, repr(rep2.get("count")))
except OSError as e:
    check("B1 healthy library: broken_links is empty", False, e)
    check("B2 healthy library: link_loops is empty", False, "skipped")
    check("B3 healthy library: count counts both selectable skills", False, "skipped")

# ---- D: an indirect A->B->A loop is reported -------------------------------
lib3 = os.path.join(_TMP, "lib-indirect", "skills")
os.makedirs(os.path.join(lib3, "core"))
a_dir = _write_skill(lib3, os.path.join("core", "aa"), "aa")
b_dir = _write_skill(lib3, os.path.join("core", "bb"), "bb")
try:
    _link(b_dir, os.path.join(a_dir, "to-b"))
    _link(a_dir, os.path.join(b_dir, "to-a"))
    rep4 = _audit(lib3)
    check("D1 indirect loop link is reported",
          any(p.endswith("/to-a") or p.endswith("/to-b")
              for p in _norm(rep4.get("link_loops"))),
          repr(rep4.get("link_loops")))
except OSError as e:
    check("D1 indirect loop link is reported", False, e)

# ---- C: fail-open on a missing library --------------------------------------
rep3 = _audit(os.path.join(_TMP, "does-not-exist"))
check("C1 missing library fails open with empty link lists",
      rep3.get("broken_links") == [] and rep3.get("link_loops") == [],
      repr((rep3.get("broken_links"), rep3.get("link_loops"))))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
