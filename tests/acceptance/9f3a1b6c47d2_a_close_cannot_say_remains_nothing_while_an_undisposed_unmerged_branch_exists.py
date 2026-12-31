#!/usr/bin/env python3
"""9f3a1b6c47d2 — a close cannot say REMAINS: nothing while an undisposed unmerged branch exists.

WHY (autodebug 20261231-2140, operator screenshot of the Git Inspector): a turn
closed with `REMAINS: nothing` while THREE branches were outside
Experimental-Refactor. The rule already existed and was right (`gitevolve`: an
unmerged branch without a disposition is a defect) — what was missing was an
ENFORCED surface at the close: diagnostics had `evo.merged_worktree_open` only,
and `remains_reconcile` looked at the turn's tool failures alone.

Contract pinned here:
  A  `unmerged_branch_items()` turns the diagnostics finding
     (`evo.unmerged_branch`) into REMAINS items — one per branch, naming it;
  B  a branch the closing words NAME is reflected, not a missing item;
  C  `reconcile(..., unmerged=[])` keeps the old contract byte-for-byte (no
     branch read when the caller passes its own list) and a clean list appends
     nothing;
  D  `reconcile` carries the branch items in `unmerged_branches` and in `items`,
     so the REMAINS loop consumes them;
  E  the wiring is real: the predicate is `diagnostics.worktree_issues`
     (`evo.unmerged_branch`), never a second copy of the rule.

Deterministic: no server, no model, no network. The home is redirected to a temp
dir BEFORE any longrun import.
Run: python3 tests/acceptance/9f3a1b6c47d2_a_close_cannot_say_remains_nothing_while_an_undisposed_unmerged_branch_exists.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-remains-branches-")
for _k in ("LONGRUN_CONFIG_DIR", "LONGRUN_SESSIONS_DIR", "LONGRUN_DATA_HOME",
           "LONGRUN_DATA_DIR"):
    os.environ[_k] = os.path.join(_tmp, _k.split("_")[-1].lower())
    os.makedirs(os.environ[_k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.plan import remains_reconcile as RR  # noqa: E402
from longrun.core import diagnostics as D  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ---- E: the predicate is the diagnostics finding, never a second copy -------
import inspect  # noqa: E402
_src = inspect.getsource(RR.unmerged_branch_items)
check("E1 the helper reads diagnostics.worktree_issues (one rule, one home)",
      "worktree_issues" in _src and "evo.unmerged_branch" in _src)
check("E2 it does NOT re-derive unmergedness itself (no git call, no merge-base)",
      "merge-base" not in _src and "repogit" not in _src, _src[:200])

# ---- A: the diagnostics findings become REMAINS items -----------------------
FAKE = [{"code": "evo.unmerged_branch", "severity": "warning",
         "source": "git:branch:evo/foo-bar", "message": "not merged"},
        {"code": "evo.unmerged_branch", "severity": "warning",
         "source": "git:branch:evo/second", "message": "not merged"},
        {"code": "evo.merged_worktree_open", "severity": "warning",
         "source": "git:worktree:evo/other", "message": "merged but open"}]
_orig = D.worktree_issues
D.worktree_issues = lambda *a, **k: list(FAKE)
try:
    items = RR.unmerged_branch_items("REMAINS\nnothing\n")
    check("A1 one item per undisposed unmerged branch (merged-worktree finding ignored)",
          len(items) == 2 and all("evo/" in i for i in items), items)
    check("A2 each item names the branch and the three dispositions",
          "evo/foo-bar" in items[0]
          and "merge" in items[0] and "retire" in items[0] and "note" in items[0],
          items[0])
    # ---- B: a branch the close NAMES is reflected, not missing ----------
    named = RR.unmerged_branch_items(
        "**REMAINS**\n- evo/foo-bar is unmerged, I am leaving it\n")
    check("B1 a NAMED branch is reflected (only the unnamed one survives)",
          len(named) == 1 and "evo/second" in named[0], named)
    both = RR.unmerged_branch_items(
        "**REMAINS**\nevo/foo-bar and evo/second are both unmerged\n")
    check("B2 naming ALL of them yields no branch item", both == [], both)
    # ---- B3: reflection is on TOKEN boundaries (evolve.review) ----------
    FAKE_SUB = [{"code": "evo.unmerged_branch", "severity": "warning",
                 "source": "git:branch:evo/foo", "message": "not merged"}]
    D.worktree_issues = lambda *a, **k: list(FAKE_SUB)
    sub = RR.unmerged_branch_items("**REMAINS**\nevo/foo-bar was left open\n")
    check("B3 a LONGER branch name does not cover the shorter one",
          len(sub) == 1 and "evo/foo " in sub[0] + " ", sub)
    D.worktree_issues = lambda *a, **k: list(FAKE)
    # ---- B4: a malformed finding never breaks the close ---------------
    D.worktree_issues = lambda *a, **k: [None, 7, "x", {"code": "evo.unmerged_branch"}]
    check("B4 malformed findings are skipped, never raised",
          RR.unmerged_branch_items("REMAINS\nnothing\n") == [])
    D.worktree_issues = lambda *a, **k: list(FAKE)   # restore for D
    # ---- D: reconcile consumes the branch items -------------------------
    rec = RR.reconcile("DONE: done.\n\n**REMAINS**\nnothing\n", [])
    check("D1 a 'nothing' close with two unmerged branches is NOT nothing",
          len(rec.get("unmerged_branches") or []) == 2
          and len(rec["items"]) == 2, rec)
    check("D2 the branch items ride in `items` for the REMAINS loop",
          all("unmerged local branch" in i for i in rec["items"]), rec["items"])
    rec_named = RR.reconcile(
        "**REMAINS**\nevo/foo-bar and evo/second stay unmerged\n", [])
    check("D3 a close that names them all appends no branch item",
          rec_named["items"] == [] and rec_named["unmerged_branches"] == [],
          rec_named)
finally:
    D.worktree_issues = _orig

# ---- C: the caller can pass its own list; the old contract still holds -----
check("C1 `unmerged=[]` (clean) appends nothing",
      RR.reconcile("**REMAINS**\nnothing\n", [],
                   unmerged=[])['items'] == [])
rec_c = RR.reconcile("**REMAINS**\nnothing\n", [], unmerged=["an unmerged local branch X"])
check("C2 a caller-supplied branch list is carried into the items",
      rec_c['items'] == ["an unmerged local branch X"]
      and rec_c['unmerged_branches'] == ["an unmerged local branch X"], rec_c)
check("C3 the signature accepts the new kwarg without breaking the old callers",
      "unmerged" in inspect.signature(RR.reconcile).parameters)
check("C4 a tool-failure item and a branch item coexist (order preserved)",
      len(RR.reconcile("DONE\n\n**REMAINS**\nnothing\n",
                       [{"tool": "shell.exec", "error": "boom"}],
                       unmerged=["an unmerged local branch Y"])["items"]) == 2)

# ---- F: the hook is wired — branch items alone must not be dropped --------
from longrun.core import httpapi  # noqa: E402
_hook = inspect.getsource(httpapi._reconcile_remains_failures)
check("F1 the hook no longer returns early when only branches are missing",
      "if not rec.get(\"missing\") and not rec.get(\"unmerged_branches\")" in _hook,
      _hook[:300])
check("F2 the hook appends rec['items'] (tool AND branch) to the loop decision",
      'rec["items"]' in _hook or "rec.get('items')" in _hook, _hook[-400:])
check("F3 the register filing stays gated on the tool failures only",
      'if rec.get("missing")' in _hook, _hook[:400])

# the end-to-end seam: a NO-FAILURE turn that left a branch undisposed
# must produce a decision the loop continues on.
FAKE2 = [{"code": "evo.unmerged_branch", "severity": "warning",
          "source": "git:branch:evo/never-merged", "message": "not merged"}]
_orig2 = D.worktree_issues
D.worktree_issues = lambda *a, **k: list(FAKE2)
try:
    dec = {"continue": True, "items": [], "message": ""}
    out_dec = httpapi._reconcile_remains_failures("probe-session",
                                                 "DONE\n\n**REMAINS**\nnothing\n",
                                                 dec)
    items = list(out_dec.get("items") or [])
    check("F4 a no-failure close with an undisposed branch is RE-OPENED with its item",
          any("evo/never-merged" in i for i in items), out_dec)
finally:
    D.worktree_issues = _orig2

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
