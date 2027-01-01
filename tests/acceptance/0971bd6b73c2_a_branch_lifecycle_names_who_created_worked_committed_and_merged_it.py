#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — actor-label semantics wording; a deliberate semantics change reddens it and the drift/regression call needs a human (run 2027-01-01_030636Z)
"""0971bd6b73c2 — a branch lifecycle names who created worked committed and merged it

WHY (measured 2026-12-09): the operator asked for the branch's TRACK HISTORY —
*"accanto a ogni cazzo di WIP o COMMIT … ci compare il codice dell'agente A1,A2,..AN
… è una trackhistory … un ciclo di vita … chi fa un worktree, chi lo ha creato e
committato, quali agenti ci hanno lavorato deve essere sempre disponibile"* — but the
WIP card only named the CURRENT owner, never the branch's LIFE, and a merge search done
by plain substring marked `wip-card-mobile` as merged by the merge of its SIBLING
`wip-card-mobile-2`. This pins the ONE lifecycle builder and its boundary rule.

Contract:
  A  `branch_lifecycle` reads the branch's OWN commits (created + committed), the merge
     that integrated it (matched COMPONENT-exact, never a prefix) and the recovered
     sessions that worked in its worktree — from the durable records only;
  B  `_merge_in` is component-exact: `wip-card-mobile` never claims the merge of
     `wip-card-mobile-2`;
  C  an already-MERGED branch still reports its commits (read from the merge), while an
     unmerged one is read from `target..branch`;
  D  the primary checkout / a branch with no record invents nothing (no lifecycle, or an
     empty one);
  E  BOTH row builders attach `lifecycle`, and the card chip + the tool contract name it.

Run: python3 tests/acceptance/0971bd6b73c2_a_branch_lifecycle_names_who_created_worked_committed_and_merged_it.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="v-0971bd6b73c2-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
for d in ("data", "cfg", "sessions", "edits"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.core import repogit as R  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


# --- A/C. end-to-end over a REAL git repo ----------------------------------------
G = os.path.join(TMP, "repo")
os.makedirs(G)
GENV = dict(os.environ)
GENV.update({
    "GIT_AUTHOR_NAME": "jagones84", "GIT_AUTHOR_EMAIL": "jagones84@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "jagones84", "GIT_COMMITTER_EMAIL": "jagones84@users.noreply.github.com",
    "GIT_CONFIG_NOSYSTEM": "1", "HOME": TMP,
})


def GIT(*a):
    return subprocess.run(["git"] + list(a), cwd=G, capture_output=True, text=True,
                          env=GENV)


GIT("init", "-q")
GIT("checkout", "-q", "-b", "base")
open(os.path.join(G, "f.txt"), "w").write("base\n")
GIT("add", "f.txt")
GIT("commit", "-q", "-m", "base commit")
GIT("checkout", "-q", "-b", "evo/alpha")
open(os.path.join(G, "f.txt"), "w").write("alpha\n")
GIT("add", "f.txt")
GIT("commit", "-q", "-m", "the alpha feature\n\nAgent: A7 · alpha-impl")
# A SIBLING branch whose merge message PREFIXES the other: the boundary must hold.
GIT("checkout", "-q", "-b", "evo/alpha-2")
open(os.path.join(G, "g.txt"), "w").write("alpha2\n")
GIT("add", "g.txt")
GIT("commit", "-q", "-m", "the alpha-2 feature\n\nAgent: A8 · alpha2-impl")
GIT("checkout", "-q", "base")
GIT("merge", "-q", "--no-ff", "evo/alpha", "-m", "merge(evo): integrate alpha into base")
GIT("merge", "-q", "--no-ff", "evo/alpha-2", "-m", "merge(evo): integrate alpha-2 into base")
# A LINKED worktree, so the report has a non-primary branch row to attribute.
WT = os.path.join(TMP, "wt-alpha-2")
GIT("worktree", "add", "-q", WT, "evo/alpha-2")

lc = R.branch_lifecycle(G, "evo/alpha", target="base")
check("A1 the merged branch reports its ONE contributed commit", lc.get("commits") == 1, lc)
# 2027-01-01 (operator: *"that green code in src panel what is? The commit code or
# the agent code? Agent code shall be used, the brief A# code"*): recogit's
# `_actor_label` now shows the A<n> AGENT CODE in the chip and keeps the raw
# session in `actor["session"]` for the tooltip. The trailer is still the full
# `A7 · alpha-impl` — that is what names the author — but the LABEL is `A7`.
_a2 = (lc.get("created") or {}).get("actor") or {}
check("A2 `created` names the author of the FIRST commit (the trailer)",
      _a2.get("label") == "A7" and _a2.get("source") == "trailer",
      lc.get("created"))
check("A3 `committed` aggregates the workers of the branch",
      [m.get("label") for m in (lc.get("committed") or [])] == ["A7"],
      lc.get("committed"))
check("A4 the merge that integrated it is found, with its actor",
      bool(lc.get("merged")) and "alpha" in (lc["merged"].get("subject") or "")
      and (lc["merged"].get("actor") or {}).get("label") == "jagones84", lc.get("merged"))
check("A5 the timeline carries created -> committed -> merged in order",
      [e["kind"] for e in lc.get("events") or []][:1] == ["created"]
      and {"created", "committed", "merged"} <= {e["kind"] for e in lc.get("events") or []},
      lc.get("events"))

# B. boundary: the sibling's merge must NOT be claimed by the other branch.
merges = R._merges_of(G, "base")
check("B1 `_merge_in` matches the branch's OWN merge",
      "alpha-2" in (R._merge_in(merges, "alpha-2") or {}).get("subject", ""),
      R._merge_in(merges, "alpha-2"))
check("B2 ... but NEVER a prefix sibling's (`alpha` must not claim `alpha-2`'s)",
      "alpha-2" not in (R._merge_in(merges, "alpha") or {}).get("subject", ""),
      R._merge_in(merges, "alpha"))

# D. no invented history.
lc_none = R.branch_lifecycle(G, "evo/never-existed", target="base")
check("D1 an unknown branch reports NO created/merged (nothing invented)",
      not lc_none.get("created") and not lc_none.get("merged")
      and (lc_none.get("commits") or 0) == 0, lc_none)
check("D2 the primary checkout is never given a branch history",
      R.branch_lifecycle(G, "base", target="base").get("commits") == 0, "")

# E. both row builders + the contract + the renderer ------------------------------
rep = R.worktrees_report(G, target="base", alive_sids=set())
rows = {w["branch"]: w for w in rep["worktrees"]}
check("E1 `worktrees_report` attaches a `lifecycle` to a real branch row",
      "lifecycle" in (rows.get("evo/alpha-2") or {}), list(rows))
lc2 = (rows.get("evo/alpha-2") or {}).get("lifecycle") or {}
check("E2 ... naming the sibling's OWN commit + merge (boundary holds in the report)",
      lc2.get("commits") == 1
      and "alpha-2" in ((lc2.get("merged") or {}).get("subject") or ""), lc2)
check("E3 the primary checkout row carries NO lifecycle (it is the trunk)",
      "lifecycle" not in (rows.get("base") or {}), rows.get("base"))
wip = R.worktree_wip(G, alive_sids=set())
check("E4 `worktree_wip` (the panel payload) attaches it too",
      any("lifecycle" in w for w in wip), wip)
rg = read("src/longrun/core/repogit.py")
check("E5 the report pays ONE merge scan and passes it into every branch",
      "_merges = _merges_of(repo, tg)" in rg and "merges=_merges" in rg, "")
reg = read("src/longrun/tools/registry.py")
check("E6 the tool contract names the lifecycle",
      "`lifecycle`" in reg and "created it, worked in it, committed and merged it" in reg, "")
js = read("webui/assets/app/20-git.js")
# 2026-12-26: the call also passes the de-dup verdict (`_gitLcWhoDup`) — the chip is
# still rendered from `wc.lifecycle`; the owner chip just keeps the agent's name
# when both chips would print it (the timeline tooltip is unchanged).
check("E7 the WIP card renders the lifecycle chip from `wc.lifecycle`",
      "function _gitLifecycleChip(" in js and "_gitLifecycleChip(wc.lifecycle, _gitLcWhoDup(wc))" in js, "")
css = read("webui/assets/app.css")
check("E8 the chip is styled", ".gitwc-life" in css and ".gitwc-life.merged" in css, "")

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
