#!/usr/bin/env python3
"""7841993235e7 — every worktree names its owner label and never "unknown"

WHY (measured 2026-12-08): the Source panel drew `agent · unknown` for a Trae
worktree the owner registry had never seen, and a `/tmp` verification worktree
(mis-read as `main`, because `_owner_of` used `main` as its catch-all) carried NO
owner chip at all. The operator: *"agent unknown … totally broken everything in
that chart — can you do professionally. That things in the backend goes also to
the agent tools that shall retrieve what's running what"*.

Contract:
  A  ONE label builder: `A82 · probe-ab · working|idle`, `main checkout`,
     `trae · worktree`, `unregistered worktree`, `scratch (detached)` — never "unknown";
  B  honest attribution over a REAL repo + linked worktrees: only the PRIMARY
     checkout is `main checkout`; any other unattributed tree is an agent tree
     (`owner=agent`, label `trae · worktree` under the superpowers root, else
     `unregistered worktree`), and a branchless tree reads `scratch (detached)`
     — a `/tmp` tree is NOT the operator's checkout;
  C  BOTH row builders carry `owner_label` + `owner_source`, so the panel and the
     agent tool `git.worktrees` name the same owner (one truth);
  D  the renderer displays `wc.owner_label` and no longer prints `unknown`;
  E  the tool contract names `owner_label`/`owner_source`.

2026-12-09 (operator: *"what does it mean that shitty `main`, `external ·
superpowers`? … the agent name shall be clear … is it trae (you)?"*): the bare
`main` chip collided with a BRANCH name and `external` read as a third party, so
the labels were made plain — `main checkout`, `trae · worktree`,
`unregistered worktree` — and this pin follows.

Run: python3 tests/acceptance/7841993235e7_every_worktree_names_its_owner_label_and_never_unknown.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as RG  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


# --- A. the ONE label builder ----------------------------------------------------
L = RG._owner_label
cases = [
    (("session", "probe-abort", "A82", True, "evo/x", "/w"), "A82 · probe-ab · working"),
    (("session", "architect", "A1", False, "evo/x", "/w"), "A1 · architec · idle"),
    (("session", "1234567890ab", "", False, "evo/x", "/w"), "12345678 · idle"),
    (("main", "", "", None, "Experimental-Refactor", "/repo"), "main checkout"),
    (("agent", "", "", None, "evo/naming", "/home/u/.config/superpowers/worktrees/p/b"),
     "trae · worktree"),
    (("agent", "", "", None, "lot/x", "/srv/elsewhere/tree"), "unregistered worktree"),
    (("agent", "", "", None, "", "/tmp/lr-base-ae9c"), "scratch (detached)"),
]
for args, want in cases:
    got = L(*args)
    check("A label %r -> %r" % (args[:2], want), got == want, got)
check("A no label is the word `unknown`",
      not any("unknown" in L(*a).lower() for a, _ in cases), "")
check("A no label is the bare misleading `main`/`external`",
      not any(L(*a) in ("main", "external") for a, _ in cases), "")

# --- B. honest attribution over REAL worktrees -----------------------------------
if shutil.which("git"):
    tmp = tempfile.mkdtemp(prefix="sf-owner-")
    try:
        repo = os.path.join(tmp, "r")
        os.makedirs(repo)

        def g(root, *args):
            return subprocess.run(["git", "-C", root] + list(args),
                                  capture_output=True, text=True)

        g(repo, "init", "-q", "-b", "main")
        g(repo, "config", "user.email", "t@t")
        g(repo, "config", "user.name", "t")
        with open(os.path.join(repo, "f"), "w") as fh:
            fh.write("base\n")
        g(repo, "add", "f")
        g(repo, "commit", "-qm", "base")

        wt_sp = os.path.join(tmp, "superpowers", "worktrees", "proj", "tree")
        os.makedirs(os.path.dirname(wt_sp), exist_ok=True)
        g(repo, "worktree", "add", wt_sp, "-b", "evo/sp")
        wt_tmp = os.path.join(tmp, "plain", "tree")
        os.makedirs(os.path.dirname(wt_tmp), exist_ok=True)
        g(repo, "worktree", "add", wt_tmp, "-b", "evo/plain")
        wt_det = os.path.join(tmp, "verify-det")
        g(repo, "worktree", "add", "--detach", wt_det, "HEAD")
        with open(os.path.join(wt_det, "README.md"), "w") as fh:
            fh.write("scratch\n")

        rep = RG.worktrees_report(repo, alive_sids=set())
        rows = {os.path.realpath(r["path"]): r for r in rep["worktrees"]}
        main_row = rows.get(os.path.realpath(repo), {})
        sp_row = rows.get(os.path.realpath(wt_sp), {})
        tmp_row = rows.get(os.path.realpath(wt_tmp), {})
        det_row = rows.get(os.path.realpath(wt_det), {})
        check("B1 the PRIMARY checkout is `main checkout`", main_row.get("owner") == "main"
              and main_row.get("owner_label") == "main checkout", main_row)
        check("B2 a superpowers tree the registry never saw names the agent root",
              sp_row.get("owner") == "agent"
              and sp_row.get("owner_label") == "trae · worktree", sp_row)
        check("B3 a plain /tmp tree is NOT the primary (was the ownerless chip)",
              tmp_row.get("owner") == "agent"
              and tmp_row.get("owner_label") == "unregistered worktree"
              and tmp_row.get("main") is False, tmp_row)
        check("B4 a branchless tree reads `scratch (detached)`",
              det_row.get("owner_label") == "scratch (detached)", det_row)
        check("B5 every row carries owner_label + owner_source",
              all(r.get("owner_label") and r.get("owner_source") in
                  ("registry", "recovered", "path", "none") for r in rep["worktrees"]),
              [(r.get("branch"), r.get("owner_label"), r.get("owner_source"))
               for r in rep["worktrees"]])
        wip = {os.path.realpath(r["path"]): r for r in RG.worktree_wip(repo)}
        check("B6 `worktree_wip` (the panel payload) uses the SAME label builder",
              wip.get(os.path.realpath(wt_sp), {}).get("owner_label")
              == "trae · worktree"
              and wip.get(os.path.realpath(repo), {}).get("owner_label") == "main checkout",
              [(r.get("branch"), r.get("owner_label")) for r in wip.values()])
        check("B7 no row anywhere says `unknown`",
              not any("unknown" in str(r.get("owner_label") or "").lower()
                      for r in list(rep["worktrees"]) + list(wip.values())), "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
else:
    print("SKIP git: not installed (the executed attribution check cannot run here)")

# --- C. both builders carry the fields (one truth) --------------------------------
rg = read("src/longrun/core/repogit.py")
check("C1 `worktrees_report` adds owner_label + owner_source",
      'row["owner_label"] = _owner_label(' in rg.split("def worktree_wip(")[0]
      and '"owner_source": own.get("source")' in rg, "")
_wwip = rg.split("def worktree_wip(")[1].split("\ndef ")[0]
check("C2 `worktree_wip` adds the SAME two fields",
      "_owner_label(" in _wwip and '"owner_source"' in _wwip, "")

# --- D. the renderer shows the server label, never "unknown" ---------------------
js = read("webui/assets/app/20-git.js")
_wc = js[js.find("const ownerLab"):js.find("const warn = wc.warn")]
check("D1 the WIP card renders `wc.owner_label`",
      "wc.owner_label" in _wc and "esc(ownerLab)" in _wc, "")
check("D2 the card no longer prints `agent · unknown`",
      "agent · unknown" not in js and 'unknown"' not in _wc, "")

# --- E. the tool contract names the fields --------------------------------------
reg = read("src/longrun/tools/registry.py")
check("E1 the git tool description names owner_label and owner_source",
      "`owner_label`" in reg and "`owner_source`" in reg, "")

ok = sum(RESULTS)
print("\n%d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
