#!/usr/bin/env python3
"""0accfbeb4ce9 — `forge.py git`: the Source Control panel's twin, from the CLI.

The WebUI's Source Control panel drives `/api/git/*`: the read verbs (`repos`,
`status`, `diff`, `log`, `branches`, `tags`) and the write verbs (`stage`/`discard`,
`commit`/`amend`, `switch`, `fetch`/`pull`/`push`/`sync`). `core/repogit.py` owns every
git subprocess (the panel never talks to git), and the routes are operator-only
(`shell.exec` cannot reach `/api/git`). The CLI had no verb for any of them — the sixth
twin-parity hole in the sweep (webhooks → teams → goal → costs/artifacts → rules → git),
so a commit, a discard or a branch switch still needed a browser.

Pins:
  A  `cmd_git` round-trips every read + write verb with `forge.req` stubbed — the exact
     (method, path, body), including the query shape and the URL-encoded `--repo`
  B  the guard family: `stage`/`discard` with no paths, `commit` with no message and
     `switch` with no name are exit 2 and make NO request
  C  the LIVE parser declares the actions and flags and routes to `cmd_git`
  D  the nine POST routes are declared once in `forge.ROUTES` (ADR-0006) and served by
     api_v02 under the same method
  E  the usage docstring documents `git`; docs/CLI.md lists the verbs + the §3 rows

Deterministic: `req` is stubbed, no server, no model, no network.
Run: python3 tests/acceptance/0accfbeb4ce9_git_cli.py
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1464-")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import forge  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


class Args:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def run(args, routes=None):
    routes = routes or {}
    calls = []

    def fake_req(method, path, body=None, **kw):
        calls.append({"method": method, "path": path, "body": body})
        return routes.get((method, path), {"ok": True})

    out = io.StringIO()
    code = 0
    old = forge.req
    forge.req = fake_req
    try:
        with contextlib.redirect_stdout(out):
            forge.cmd_git(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        forge.req = old
    return out.getvalue(), code, calls


def call_of(calls, method, path):
    for c in calls:
        if c["method"] == method and c["path"] == path:
            return c
    return None


def one(calls):
    return calls[0] if calls else {}


# ------------------------------------------------ A: the read verbs ----
o, code, calls = run(Args(action="status", session="s1"))
check("A1 `status --session` GETs /api/git/status?session=",
      one(calls).get("method") == "GET" and one(calls).get("path") == "/api/git/status?session=s1",
      calls)

o, code, calls = run(Args(action="repos", session="s1", repo="/w/repo"))
check("A2 `repos --repo` URL-encodes the repo root in the query",
      one(calls).get("path") == "/api/git/repos?session=s1&repo=%2Fw%2Frepo", calls)

o, code, calls = run(Args(action="diff", session="s1", repo=None,
                          path="src/a.py", staged=True, sha=None))
check("A3 `diff --path --staged` builds path= + staged=1",
      one(calls).get("path") == "/api/git/diff?session=s1&path=src%2Fa.py&staged=1", calls)

o, code, calls = run(Args(action="diff", session="s1", repo=None,
                          path=None, staged=False, sha="abc123"))
check("A4 `diff --sha` builds sha=",
      one(calls).get("path") == "/api/git/diff?session=s1&sha=abc123", calls)

o, code, calls = run(Args(action="log", session="s1", repo=None, limit=7))
check("A5 `log --limit` builds limit=",
      one(calls).get("path") == "/api/git/log?session=s1&limit=7", calls)

o, code, calls = run(Args(action="branches", session=None, repo=None))
check("A6 `branches` with no session hits the bare route",
      one(calls).get("path") == "/api/git/branches", calls)

o, code, calls = run(Args(action="tags", session="s1", repo=None, limit=3))
check("A7 `tags --limit` builds limit=",
      one(calls).get("path") == "/api/git/tags?session=s1&limit=3", calls)

# ------------------------------------------------ A: the write verbs ----
o, code, calls = run(Args(action="stage", session="s1", repo=None, paths=["a.py", "b.py"]))
b = one(calls).get("body") or {}
check("A8 `stage PATHS...` POSTs {session, paths}",
      one(calls).get("method") == "POST" and one(calls).get("path") == "/api/git/stage"
      and b == {"session": "s1", "paths": ["a.py", "b.py"]}, (calls, b))

o, code, calls = run(Args(action="stage", session="s1", repo=None, paths=["a.py"], unstage=True))
b = one(calls).get("body") or {}
check("A9 `stage --unstage` adds {unstage:true}",
      b.get("unstage") is True and b.get("paths") == ["a.py"], b)

o, code, calls = run(Args(action="discard", session="s1", repo="/r", paths=["c.py"]))
b = one(calls).get("body") or {}
check("A10 `discard PATHS --repo` POSTs {session, repo, paths}",
      one(calls).get("path") == "/api/git/discard"
      and b == {"session": "s1", "repo": "/r", "paths": ["c.py"]}, b)

o, code, calls = run(Args(action="commit", session="s1", repo=None, message="feat: x"))
b = one(calls).get("body") or {}
check("A11 `commit --message` POSTs {session, message}",
      one(calls).get("path") == "/api/git/commit" and b == {"session": "s1", "message": "feat: x"},
      b)

o, code, calls = run(Args(action="amend", session="s1", repo=None, message=None))
b = one(calls).get("body") or {}
check("A12 `amend` with no message POSTs just {session}",
      one(calls).get("path") == "/api/git/amend" and b == {"session": "s1"}, b)

o, code, calls = run(Args(action="switch", session="s1", repo=None, name="dev", create=True))
b = one(calls).get("body") or {}
check("A13 `switch --name --create` POSTs {session, name, create:true}",
      one(calls).get("path") == "/api/git/switch"
      and b == {"session": "s1", "name": "dev", "create": True}, b)

for verb, route in (("fetch", "/api/git/fetch"), ("pull", "/api/git/pull"),
                    ("sync", "/api/git/sync")):
    o, code, calls = run(Args(action=verb, session="s1", repo=None))
    check("A14 `%s` POSTs the bare %s" % (verb, route),
          one(calls).get("method") == "POST" and one(calls).get("path") == route, calls)

o, code, calls = run(Args(action="push", session="s1", repo=None, set_upstream=True))
b = one(calls).get("body") or {}
check("A15 `push --set-upstream` adds {set_upstream:true}",
      one(calls).get("path") == "/api/git/push" and b.get("set_upstream") is True, b)

o, code, calls = run(Args(action="push", session="s1", repo=None, set_upstream=False))
b = one(calls).get("body") or {}
check("A16 `push` without --set-upstream sends no flag",
      "set_upstream" not in b, b)

# ------------------------------- A17-A21: the lifecycle verbs (2026-12-07) ----
o, code, calls = run(Args(action="worktree-lock", session="s1", repo="/r",
                          path="/wt/x", reason="driving it"))
b = one(calls).get("body") or {}
check("A17 `worktree-lock --path --reason` POSTs {action:lock, path, reason}",
      one(calls).get("path") == "/api/git/worktree"
      and b == {"session": "s1", "repo": "/r", "action": "lock", "path": "/wt/x",
                "reason": "driving it"}, b)

o, code, calls = run(Args(action="worktree-unlock", session="s1", repo=None, path="/wt/x"))
b = one(calls).get("body") or {}
check("A18 `worktree-unlock --path` POSTs {action:unlock, path}",
      one(calls).get("path") == "/api/git/worktree"
      and b == {"session": "s1", "action": "unlock", "path": "/wt/x"}, b)

o, code, calls = run(Args(action="tag-create", session="s1", repo=None,
                          name="v1.0", ref="abc123", message="release", force=True))
b = one(calls).get("body") or {}
check("A19 `tag-create --name --ref --message --force` POSTs {action:create,…}",
      one(calls).get("path") == "/api/git/tag"
      and b == {"session": "s1", "action": "create", "name": "v1.0", "ref": "abc123",
                "message": "release", "force": True}, b)

o, code, calls = run(Args(action="tag-delete", session="s1", repo=None, name="v0.9"))
b = one(calls).get("body") or {}
check("A20 `tag-delete --name` POSTs {action:delete, name}",
      one(calls).get("path") == "/api/git/tag"
      and b == {"session": "s1", "action": "delete", "name": "v0.9"}, b)

o, code, calls = run(Args(action="tag-push", session="s1", repo=None, name="v1.0", remote="up"))
b = one(calls).get("body") or {}
check("A21 `tag-push --name --remote` POSTs {action:push, name, remote}",
      one(calls).get("path") == "/api/git/tag"
      and b == {"session": "s1", "action": "push", "name": "v1.0", "remote": "up"}, b)
o, code, calls = run(Args(action="tag-push", session="s1", repo=None, name=None, remote=None))
b = one(calls).get("body") or {}
check("A21b `tag-push` with no name pushes every tag (no name/remote keys)",
      one(calls).get("path") == "/api/git/tag" and b == {"session": "s1", "action": "push"}, b)

# ------------------------------- A22-A25: the history actions (2026-12-07) ----
o, code, calls = run(Args(action="cherry-pick", session="s1", repo=None, sha="abc123"))
b = one(calls).get("body") or {}
check("A22 `cherry-pick --sha` POSTs {sha}",
      one(calls).get("path") == "/api/git/cherry-pick"
      and b == {"session": "s1", "sha": "abc123"}, b)

o, code, calls = run(Args(action="revert", session="s1", repo=None, sha="abc123", no_commit=True))
b = one(calls).get("body") or {}
check("A23 `revert --sha --no-commit` POSTs {sha, no_commit:true}",
      one(calls).get("path") == "/api/git/revert"
      and b == {"session": "s1", "sha": "abc123", "no_commit": True}, b)

o, code, calls = run(Args(action="reset", session="s1", repo=None, ref="abc123",
                          mode="hard", force=True))
b = one(calls).get("body") or {}
check("A24 `reset --ref --mode hard --force` POSTs {ref, mode, force:true}",
      one(calls).get("path") == "/api/git/reset"
      and b == {"session": "s1", "ref": "abc123", "mode": "hard", "force": True}, b)
o, code, calls = run(Args(action="reset", session="s1", repo=None, ref="abc123",
                          mode=None, force=False))
b = one(calls).get("body") or {}
check("A24b `reset` with no --mode defaults to mixed (and no force flag)",
      b.get("mode") == "mixed" and "force" not in b, b)

o, code, calls = run(Args(action="history", session="s1", repo=None))
check("A25 `history` GETs /api/git/history?session=",
      one(calls).get("method") == "GET"
      and one(calls).get("path") == "/api/git/history?session=s1", calls)
o, code, calls = run(Args(action="history-abort", session="s1", repo=None))
check("A25b `history-abort` POSTs the bare /api/git/history",
      one(calls).get("method") == "POST"
      and one(calls).get("path") == "/api/git/history", calls)

# ------------------------------------------------- B: the guard family ----
for act in ("stage", "discard"):
    o, code, calls = run(Args(action=act, session="s1", repo=None, paths=[]))
    check("B1 `%s` with no paths exits 2 and makes no request" % act,
          code == 2 and not calls and "error" in o, (code, calls, o[:80]))

o, code, calls = run(Args(action="commit", session="s1", repo=None, message=None))
check("B2 `commit` with no message exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))

o, code, calls = run(Args(action="switch", session="s1", repo=None, name=None))
check("B3 `switch` with no name exits 2 and makes no request",
      code == 2 and not calls and "error" in o, (code, calls, o[:80]))

# ------------------------------------------------------ C: the live parser ----
parser = forge._build_parser()
_sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices)
choices = _sub.choices
check("C1 the `git` subcommand exists", "git" in choices)

WRITE_ACTS = {"stage", "discard", "commit", "amend", "switch", "fetch", "pull", "push", "sync",
              # 2026-12-07: the branch/worktree LIFECYCLE (the operator's "tutti i comandi
              # dai branch e worktree … eliminarli, fare fork").
              "branch-create", "branch-delete", "branch-rename",
              "worktree-add", "worktree-remove", "worktree-prune", "fork",
              # 2026-12-07 (this round): the worktree LOCK/UNLOCK and the tag LIFECYCLE
              # — same two doors (`/api/git/worktree`, `/api/git/tag`). Intended surface.
              "worktree-lock", "worktree-unlock",
              "tag-create", "tag-delete", "tag-push",
              # 2026-12-07 (history slice): the commit-level HISTORY actions — apply one
              # commit (cherry-pick), undo one (revert), move the branch tip (reset), and
              # the abort of a conflicted pick/revert. Intended surface.
              "cherry-pick", "revert", "reset", "history-abort"}
READ_ACTS = {"repos", "status", "diff", "log", "branches", "tags", "history",
             # 2026-12-08: the agent's `git.conflicts` verb (a PAUSED merge/rebase/
             # cherry-pick/revert: files + summary), the SAME /api/git/history read —
             # intended surface.
             "conflicts"}

if "git" in choices:
    gp = choices["git"]
    acts = set()
    for a in gp._actions:
        if a.choices and not a.option_strings:
            acts = set(a.choices)
    check("C2 git actions are the read + write verbs",
          acts == READ_ACTS | WRITE_ACTS, acts)
    opts = {o for a in gp._actions for o in a.option_strings}
    check("C3 the flag set is complete",
          {"--session", "--repo", "--path", "--staged", "--sha", "--limit", "--message",
           "--name", "--create", "--unstage", "--set-upstream",
           "--new-name", "--base", "--force",
           # 2026-12-07 (this round): tag/worktree flags — intended surface.
           "--ref", "--reason", "--remote",
           # 2026-12-07 (history slice): reset's mode + revert's no-commit.
           "--mode", "--no-commit"} <= opts, opts)

ns = parser.parse_args(["git", "stage", "a.py", "b.py", "--session", "s1"])
check("C4 the parser routes `git stage PATHS... [opts]` to cmd_git",
      ns.fn is forge.cmd_git and ns.action == "stage" and ns.paths == ["a.py", "b.py"]
      and ns.session == "s1", ns)

ns = parser.parse_args(["git", "commit", "--message", "hi"])
check("C4b the parser routes `git commit --message` to cmd_git (no paths needed)",
      ns.fn is forge.cmd_git and ns.action == "commit" and ns.message == "hi" and ns.paths == [],
      ns)

ns = parser.parse_args(["git", "push", "--set-upstream", "--session", "s1"])
check("C5 the parser routes `git push --set-upstream` to cmd_git",
      ns.fn is forge.cmd_git and ns.action == "push" and ns.set_upstream and ns.session == "s1",
      ns)

# ------------------------------------------------ D: declared once + served ----
_DECLARED = {
    "api_git_stage": ("POST", "/api/git/stage"),
    "api_git_discard": ("POST", "/api/git/discard"),
    "api_git_commit": ("POST", "/api/git/commit"),
    "api_git_amend": ("POST", "/api/git/amend"),
    "api_git_switch": ("POST", "/api/git/switch"),
    "api_git_fetch": ("POST", "/api/git/fetch"),
    "api_git_pull": ("POST", "/api/git/pull"),
    "api_git_push": ("POST", "/api/git/push"),
    "api_git_sync": ("POST", "/api/git/sync"),
    # 2026-12-07: the lifecycle routes (one door per family).
    "api_git_branch": ("POST", "/api/git/branch"),
    "api_git_worktree": ("POST", "/api/git/worktree"),
    "api_git_fork": ("POST", "/api/git/fork"),
    # 2026-12-07 (this round): the tag LIFECYCLE route.
    "api_git_tag": ("POST", "/api/git/tag"),
    # 2026-12-07 (history slice): cherry-pick / revert / reset and the history state/abort.
    "api_git_cherry_pick": ("POST", "/api/git/cherry-pick"),
    "api_git_revert": ("POST", "/api/git/revert"),
    "api_git_reset": ("POST", "/api/git/reset"),
    "api_git_history": ("GET", "/api/git/history"),
    "api_git_history_abort": ("POST", "/api/git/history"),
}
check("D1 the eighteen write routes are declared once (ADR-0006)",
      all(forge.ROUTES.get(k) == v for k, v in _DECLARED.items()),
      [k for k, v in _DECLARED.items() if forge.ROUTES.get(k) != v])

api_src = open(os.path.join(REPO, "src", "longrun", "core", "api_v02.py"),
               encoding="utf-8").read()
# the path may carry a hyphen now (`/api/git/cherry-pick`), so the class includes it.
_served = re.findall(r'path == "(/api/git/[a-z-]+)"', api_src)
check("D2 api_v02 serves the git GET + POST routes",
      all(("/api/git/" + v) in _served for v in
          ("repos", "status", "diff", "log", "branches", "tags",
           "stage", "discard", "commit", "amend", "switch", "fetch", "pull", "push", "sync",
           "branch", "worktree", "fork", "tag",
           "cherry-pick", "revert", "reset", "history")),
      sorted(set(_served)))

# ------------------------------------------------- E: documented --------
usage = forge.__doc__ or ""
check("E1 the usage block documents the `git` subcommand",
      re.search(r"\bgit repos\b", usage) is not None)

cli_doc = open(os.path.join(REPO, "docs", "CLI.md"), encoding="utf-8").read()
check("E2 docs/CLI.md lists the git verbs",
      all(v in cli_doc for v in ("git status", "git commit", "git switch", "git sync")))
check("E3 docs/CLI.md §3 lists the git routes",
      "| GET | `/api/git/status` |" in cli_doc and "| POST | `/api/git/commit` |" in cli_doc)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
