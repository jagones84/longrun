#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (GitLens' HISTORY actions: cherry-pick / revert / reset (+ the abort).) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""0acbc792f487 — GitLens' HISTORY actions: cherry-pick / revert / reset (+ the abort).

Operator (2026-12-07): *"tutti i comandi dai branch e worktree per fare cose … e chissa che
altre cose … e scarna la UI del source control rispetto a cio che si puo fare"*. GitLens'
commit row offers Cherry Pick, Revert Commit and Reset Current Branch to Here…; the panel
had none. This pins the SAME backend the commit menu drives (`core/repogit.py`), so a
commit is applied, undone or a branch tip is moved from the UI, the CLI (`forge.py git …`)
and the `git.*` tools — ONE implementation, three doors. A conflict is DATA (never a silent
half-applied tree): `history_state`/`history_abort` give the exit.

Deterministic: throwaway git repos under a temp dir, no server, no model, no network.
Run: python3 tests/acceptance/0acbc792f487_scm_history_actions.py
"""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1710-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_GIT_WORKTREES_ROOT"] = os.path.join(TMP, "wts")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import repogit  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:300]) if detail else ""))


def git(cwd, *args):
    return subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, text=True)


def head(cwd):
    return git(cwd, "rev-parse", "HEAD").stdout.strip()


def mk_repo(name):
    p = os.path.join(TMP, name)
    os.makedirs(p)
    git(p, "init", "-q", "-b", "main")
    git(p, "config", "user.email", "t@example.com")
    git(p, "config", "user.name", "t")
    git(p, "config", "commit.gpgsign", "false")
    return p


def write(p, name, text):
    open(os.path.join(p, name), "w").write(text)


def commit_all(p, msg):
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", msg)
    return head(p)


# ============================================================ A. cherry-pick / revert
A = mk_repo("A")
write(A, "a.txt", "one\n")
C1 = commit_all(A, "first")
git(A, "checkout", "-q", "-b", "feat")
write(A, "b.txt", "feat-only\n")
C2 = commit_all(A, "feat adds b")             # on `feat`
git(A, "checkout", "-q", "main")
write(A, "m.txt", "main-only\n")              # main DIVERGES, so the pick is a distinct commit
commit_all(A, "main-only work")

# GitLens "Cherry Pick": apply C2 on main as a NEW commit; the source branch is untouched.
r = repogit.cherry_pick(A, C2)
CP_HEAD = head(A)
check("cherry_pick applies the commit: its change lands here as a NEW commit",
      r.get("ok") and os.path.exists(os.path.join(A, "b.txt")) and CP_HEAD != C1
      and CP_HEAD != C2 and r.get("head") == CP_HEAD, r)
check("cherry_pick leaves the SOURCE branch/commit untouched",
      git(A, "rev-parse", "feat").stdout.strip() == C2
      and git(A, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main")

# GitLens "Revert Commit": undo the cherry-picked commit with a NEW commit (no rewrite).
r = repogit.revert(A, CP_HEAD)
check("revert adds a commit that undoes the named one",
      r.get("ok") and not os.path.exists(os.path.join(A, "b.txt"))
      and head(A) != CP_HEAD and r.get("sha") == CP_HEAD, r)
check("revert never rewrites history (the reverted commit is still an ancestor)",
      git(A, "merge-base", "--is-ancestor", CP_HEAD, "HEAD").returncode == 0)

# revert --no-commit: the inverse is STAGED, HEAD does not move.
write(A, "c.txt", "c\n")
C3 = commit_all(A, "add c")
before_rev = head(A)
r = repogit.revert(A, C3, no_commit=True)
check("revert(no_commit=True) stages the inverse WITHOUT a new commit",
      r.get("ok") and head(A) == before_rev
      and "c.txt" not in git(A, "ls-files").stdout.split(), r)
git(A, "reset", "-q", "--hard")
git(A, "clean", "-qfd")

check("cherry_pick refuses a sha that is not a commit",
      repogit.cherry_pick(A, "nope").get("ok") is False
      and repogit.cherry_pick(A, "").get("ok") is False)
check("revert refuses a sha that is not a commit",
      repogit.revert(A, "nope").get("ok") is False)


# ============================================================ B. reset (soft/mixed/hard)
def dirty_repo(name):
    """c1 (a.txt one) + c2 (a.txt two), then an UNCOMMITTED edit — c1's sha is returned."""
    p = mk_repo(name)
    write(p, "a.txt", "one\n")
    c1 = commit_all(p, "first")
    write(p, "a.txt", "two\n")
    commit_all(p, "second")
    write(p, "a.txt", "dirty\n")
    return p, c1


B, B1 = dirty_repo("Bsoft")
r = repogit.reset(B, "HEAD~1", mode="soft")
check("reset --soft moves the tip and keeps the change STAGED",
      r.get("ok") and head(B) == B1
      and open(os.path.join(B, "a.txt")).read() == "dirty\n"
      and "a.txt" in git(B, "diff", "--cached", "--name-only").stdout, r)

B, B1 = dirty_repo("Bmixed")
r = repogit.reset(B, "HEAD~1", mode="mixed")
check("reset --mixed (the default) moves the tip and UNSTAGES the change",
      r.get("ok") and head(B) == B1
      and open(os.path.join(B, "a.txt")).read() == "dirty\n"
      and "a.txt" in git(B, "diff", "--name-only").stdout
      and git(B, "diff", "--cached", "--name-only").stdout.strip() == "", r)
Bd, Bd1 = dirty_repo("Bdef")
check("reset with no --mode defaults to mixed",
      repogit.reset(Bd, "HEAD~1").get("ok") is True and head(Bd) == Bd1)

B, B1 = dirty_repo("Bhard")
before = head(B)
r = repogit.reset(B, "HEAD~1", mode="hard")
check("reset --hard REFUSES without force (it would discard the working tree)",
      r.get("ok") is False and r.get("hard") is True and head(B) == before
      and open(os.path.join(B, "a.txt")).read() == "dirty\n", r)
r = repogit.reset(B, "HEAD~1", mode="hard", force=True)
check("reset --hard with force moves the tip and DISCARDS the change",
      r.get("ok") and head(B) == B1 and open(os.path.join(B, "a.txt")).read() == "one\n", r)

Bm, _ = dirty_repo("Bmode")
check("reset refuses an unknown mode",
      repogit.reset(Bm, "HEAD~1", mode="squash").get("ok") is False)
Br, _ = dirty_repo("Bref")
check("reset refuses a ref that is not a commit",
      repogit.reset(Br, "nope").get("ok") is False)

# ============================================================ C. conflict -> state -> abort
C = mk_repo("C")
write(C, "a.txt", "base\n")
commit_all(C, "base")
git(C, "checkout", "-q", "-b", "side")
write(C, "a.txt", "side\n")
C_SIDE = commit_all(C, "side change")
git(C, "checkout", "-q", "main")
write(C, "a.txt", "main\n")
commit_all(C, "main change")

r = repogit.cherry_pick(C, C_SIDE)
check("cherry_pick reports a conflict as DATA (never a silent half-apply)",
      r.get("ok") is False and r.get("conflict") is True, r)
st = repogit.history_state(C)
check("history_state names the in-progress cherry-pick", st.get("op") == "cherry-pick", st)
r = repogit.history_abort(C)
check("history_abort clears the conflicted cherry-pick",
      r.get("ok") and repogit.history_state(C).get("op") == ""
      and git(C, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main", r)
check("history_abort with nothing in flight reports it",
      repogit.history_abort(C).get("ok") is False)
check("history_state is quiet on a clean tree",
      repogit.history_state(C).get("op") == "")

# ============================================================ D. the TOOLS (same backend)
from longrun.tools import registry as REG  # noqa: E402

WANT = {"cherry_pick": ["sha"], "revert": ["sha"], "reset": ["ref"]}
for verb, req in WANT.items():
    name = "git." + verb
    spec = REG.tool_spec(name) or {}
    sch = spec.get("schema") or {}
    row = REG.effect_row(name) or {}
    gate = REG.subtool_gate(name, {})
    check("tool %s: effect=write, required=%s, gated" % (name, req),
          row.get("effect") == "write" and list(sch.get("required") or []) == req and bool(gate),
          (row.get("effect"), sch.get("required"), bool(gate)))
_gitprops = ((REG.tool_spec("git") or {}).get("schema") or {}).get("properties") or {}
check("the git tool declares the history action enum + the mode/no_commit fields",
      all(v in _gitprops.get("action", {}).get("enum", []) for v in ("cherry_pick", "revert", "reset"))
      and "mode" in _gitprops and "no_commit" in _gitprops)
# `mode` is ONE property shared by review (reviewer mode) and reset (working-tree mode):
# each ACTION must narrow it to its OWN enum — a duplicate key once let reset advertise
# review's values and swallow the reset modes (caught by ruff F601).
_reset_props = (((REG.tool_spec("git.reset") or {}).get("schema") or {}).get("properties") or {})
_review_props = (((REG.tool_spec("git.review") or {}).get("schema") or {}).get("properties") or {})
check("git.reset advertises ONLY soft/mixed/hard",
      (_reset_props.get("mode") or {}).get("enum") == ["soft", "mixed", "hard"], _reset_props.get("mode"))
check("git.review advertises ONLY review/ai/orient",
      (_review_props.get("mode") or {}).get("enum") == ["review", "ai", "orient"], _review_props.get("mode"))

# ============================================================ E. API + UI + CLI wired
_api = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"), encoding="utf-8").read()
check("api: cherry-pick / revert / reset are served by their own handlers",
      '"/api/git/cherry-pick"' in _api and "def git_cherry_pick(body)" in _api
      and '"/api/git/revert"' in _api and "def git_revert(body)" in _api
      and '"/api/git/reset"' in _api and "def git_reset(body)" in _api)
check("api: /api/git/history is BOTH the read (state) and the write (abort)",
      '"/api/git/history"' in _api and "def git_history(qs" in _api
      and "def git_history_abort(body)" in _api)

_ui = open(os.path.join(REPO, "webui", "assets", "app", "20-git.js"), encoding="utf-8").read()
check("ui: the commit menu offers cherry-pick / revert / reset",
      '"Cherry-pick " + short + " onto " + br' in _ui
      and '"Revert " + short' in _ui and '"Reset " + br + " to " + short' in _ui)
check("ui: those items call the new doors",
      "act: () => gitCherryPick(repo, sha)" in _ui
      and "act: () => gitRevert(repo, sha)" in _ui
      and "act: () => gitResetMenu(repo, sha," in _ui)
check("ui: gitCherryPick / gitRevert POST the new routes",
      "async function gitCherryPick(" in _ui and '"/api/git/cherry-pick"' in _ui
      and "async function gitRevert(" in _ui and '"/api/git/revert"' in _ui)
check("ui: the reset MODE picker offers soft / mixed / hard and posts the route",
      "function gitResetMenu(" in _ui and '"/api/git/reset"' in _ui
      and '"soft"' in _ui and '"mixed"' in _ui and '"hard"' in _ui)
check("ui: a HARD reset forces the confirm flag",
      "async function _gitReset(" in _ui and "body.force = true" in _ui)
check("ui: the repository menu reads /api/git/history and offers the ABORT first",
      '"/api/git/history?' in _ui and "hist.op" in _ui
      and '"Abort the in-progress " + hist.op' in _ui
      and "async function _gitHistoryConflict(" in _ui and '"/api/git/history"' in _ui)
check("ui: a conflicting pick/revert routes the user to the abort",
      "if (r && r.conflict) { await _gitHistoryConflict(repo, r.error); return; }" in _ui)

_forge = open(os.path.join(REPO, "src", "longrun", "core", "forge.py"), encoding="utf-8").read()
check("cli: the git action list carries the history verbs",
      all(('"%s"' % a) in _forge for a in ("cherry-pick", "revert", "reset", "history", "history-abort")))
check("cli: the history routes are declared in ROUTES",
      '"api_git_cherry_pick"' in _forge and '"/api/git/cherry-pick"' in _forge
      and '"api_git_reset"' in _forge and '"api_git_history"' in _forge)
check("cli: the write map routes the verbs to their handlers",
      '"cherry-pick": "api_git_cherry_pick"' in _forge and '"revert": "api_git_revert"' in _forge
      and '"reset": "api_git_reset"' in _forge and '"history-abort": "api_git_history_abort"' in _forge)

_cli = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("docs: CLI.md lists the history verbs and routes",
      "git cherry-pick --sha" in _cli and "git revert --sha" in _cli
      and "git reset --ref" in _cli and "| POST | `/api/git/reset` |" in _cli
      and "| GET | `/api/git/history` |" in _cli)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
