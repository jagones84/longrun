#!/usr/bin/env python3
"""72e673ddc901 — parallel self-evolution: files overlap, merge order, rebase, conflict naming.

The operator's core question: "how do I run MANY branches and then merge them without
making a mess?". The controller already gives each experiment its own worktree; what was
missing is the READS that let a caller plan: which open branches touch the SAME files
(`overlaps`), a deterministic merge ORDER (`plan`), a way to re-attach a branch left
behind after another merge (`rebase`), and a merge conflict that NAMES the files.

Deterministic, no model, no network, no server. Drives the REAL controller on a fixture
repo (LONGRUN_EVO_REPO / LONGRUN_EVO_ROOT / LONGRUN_EVO_ENABLED).
Run: python3 tests/acceptance/06d8a6c98bdd_evo_overlap_plan.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def _git(root, *argv):
    return subprocess.run(["git", "-C", root] + list(argv), capture_output=True, text=True)


def _write(path, rel, text):
    p = os.path.join(path, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


def _mk(ev, name, rel_src, src_text):
    """Create an experiment and commit a src+test change inside its worktree."""
    r = ev.create(name)
    assert r.get("ok"), "create %s failed: %s" % (name, r.get("error"))
    _write(r["path"], rel_src, src_text)
    _write(r["path"], "tests/acceptance/t%s.py" % name, "1\n")
    c = ev.commit(name, "change %s" % name, changes=["touch %s" % rel_src])
    assert c.get("ok"), "commit %s failed: %s" % (name, c.get("error"))
    return r["path"]


with tempfile.TemporaryDirectory() as d:
    repo = os.path.join(d, "repo")
    os.makedirs(os.path.join(repo, "src", "longrun"))
    os.makedirs(os.path.join(repo, "tests", "acceptance"))
    _git(repo, "init", "-q", "-b", "Experimental-Refactor")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _write(repo, "src/longrun/m.py", "v=1\n")
    _write(repo, "src/longrun/same.py", "v=1\n")      # two experiments will clash on this
    _write(repo, "tests/acceptance/t.py", "x=1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "branch", "master")

    os.environ["LONGRUN_EVO_REPO"] = repo
    os.environ["LONGRUN_EVO_ROOT"] = os.path.join(d, "wt")
    os.environ["LONGRUN_EVO_BASE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_MERGE"] = "Experimental-Refactor"
    os.environ["LONGRUN_EVO_ENABLED"] = "1"

    from longrun.core import evolution as ev  # noqa: E402

    # ── A · status carries the overlaps read ────────────────────────────────
    st = ev.status()
    check("A1 status() exposes `overlaps`", isinstance(st.get("overlaps"), dict))
    check("A2 overlaps carries files/shared/behind_head",
          all(k in (st.get("overlaps") or {}) for k in ("files", "shared", "behind_head")))

    # ── B · DISJOINT experiments ⇒ any merge order is safe ───────────────────
    _mk(ev, "x", "src/longrun/filex.py", "x=1\n")
    _mk(ev, "y", "src/longrun/filey.py", "y=1\n")
    ov = ev.overlaps()
    check("B1 two disjoint experiments ⇒ shared is empty", ov["shared"] == [], ov["shared"])
    check("B2 overlaps reports them DISJOINT", ov["disjoint"] is True)
    check("B3 both appear in `files` with their changed paths",
          "src/longrun/filex.py" in ov["files"].get("x", [])
          and "src/longrun/filey.py" in ov["files"].get("y", []), ov["files"])

    mx = ev.merge("x")
    check("B4 merge of a disjoint experiment succeeds", mx.get("ok"), mx.get("error"))
    ov_x = ev.overlaps()
    check("B5 the merged experiment LEAVES the plan (nothing pending)",
          "x" not in ov_x["files"], ov_x["files"])
    check("B6 the remaining experiment is BEHIND head (the runner moved)",
          ov_x["behind_head"].get("y", 0) >= 1, ov_x["behind_head"])

    # ── C · rebase re-attaches a behind experiment (no dead conflict) ────────
    rb = ev.rebase("y")
    check("C1 rebase of a behind experiment succeeds", rb.get("ok"), rb.get("error"))
    check("C2 rebase reports it is now on the moved head",
          rb.get("ok") and not rb.get("up_to_date") and rb.get("onto"))
    my = ev.merge("y")
    check("C3 the re-attached experiment merges cleanly", my.get("ok"), my.get("error"))
    check("C4 with everything merged, overlaps is empty and disjoint",
          ev.overlaps()["files"] == {} and ev.overlaps()["disjoint"] is True)

    # rebase on a branch already on HEAD is a no-op, not an error
    ev.create("z")
    rz = ev.rebase("z")
    check("C5 rebase of an up-to-date experiment is a no-op", rz.get("ok") and rz.get("up_to_date"),
          rz)

    # ── D · OVERLAPPING experiments ⇒ overlaps + plan make the order explicit ─
    _mk(ev, "p", "src/longrun/same.py", "p=1\n")
    _mk(ev, "q", "src/longrun/same.py", "q=1\n")
    ov2 = ev.overlaps()
    pair = [s for s in ov2["shared"] if {s["a"], s["b"]} == {"p", "q"}]
    check("D1 the overlapping pair is reported", len(pair) == 1, ov2["shared"])
    check("D2 it names the SHARED file", pair and "src/longrun/same.py" in pair[0]["files"], pair)
    check("D3 overlaps is no longer disjoint", ov2["disjoint"] is False)

    pl = ev.plan()
    chain = [c for c in pl["chains"] if set(c["shared_with"]) == {"p", "q"}]
    check("D4 plan groups p and q into ONE chain", len(chain) == 1, pl["chains"])
    seq = chain[0]["sequence"] if chain else []
    check("D5 the chain sequences them (first merges, rest need rebase)",
          len(seq) == 2 and seq[0]["reason"] == "merge first"
          and seq[1]["reason"].startswith("needs-rebase"), seq)
    check("D6 no pending experiment is disjoint here, so `order` is empty",
          pl["order"] == [], pl["order"])

    # ── E · a conflicting merge NAMES the files (no blind failure) ──────────
    mp = ev.merge("p")
    check("E1 the first overlapping experiment merges", mp.get("ok"), mp.get("error"))
    mq = ev.merge("q")
    check("E2 the second (same hunk) merge is refused as a conflict",
          not mq.get("ok") and mq.get("conflicts"), mq)
    check("E3 the conflict NAMES the file", "src/longrun/same.py" in (mq.get("conflicts") or []),
          mq.get("conflicts"))
    check("E4 the conflict carries a rebase hint", "rebase" in str(mq.get("hint") or ""))

    # ── F · rebase on a genuine conflict aborts and names the files ──────────
    rq = ev.rebase("q")
    check("F1 rebase on a real conflict is refused", not rq.get("ok"), rq)
    check("F2 it names the conflicting file", "src/longrun/same.py" in (rq.get("conflicts") or []),
          rq.get("conflicts"))
    check("F3 the experiment worktree is left clean after the abort",
          _git(os.path.join(d, "wt", "evo-q"), "status", "--porcelain").stdout == "")

    # ── G · nothing leaked outside the fixture repo ─────────────────────────
    check("G the controller is pinned to the fixture repo", ev.repo_root() == repo)

    for k in ("LONGRUN_EVO_REPO", "LONGRUN_EVO_ROOT", "LONGRUN_EVO_BASE",
              "LONGRUN_EVO_MERGE", "LONGRUN_EVO_ENABLED"):
        os.environ.pop(k, None)

print("\n---\nv1519: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
