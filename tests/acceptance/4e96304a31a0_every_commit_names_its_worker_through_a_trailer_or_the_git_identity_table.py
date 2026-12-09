#!/usr/bin/env python3
"""4e96304a31a0 — every commit names its worker (trailer, else the identity table)

WHY (measured 2026-12-09): the graph showed only the HUMAN git name beside a commit
(`jagones84`), so the operator could not see WHICH agent or WHICH outside app produced
it. *"accanto a ogni cazzo di WIP o COMMIT … ci compare il codice dell'agente A1,A2,..AN
… voglio sapere quale agente longrun o che app esterna ha fatto il lavoro, esempio
trae, vscode, claude code se lasciano traccia"*. The traces ALREADY exist in this
repository (186 commits carry an `Agent:` trailer; `trae-solo-agent <solo-agent@trae.ai>`
appears as a COMMITTER), so the answer is read from them, never guessed.

Contract:
  A  `_trailers` reads the message footer (`Key: value`, a folded continuation line),
     and a BULLET (`- foo: bar`) or a bare line is not a trailer;
  B  `_actor_of` precedence: an explicit trailer (`Agent:` then Generated-by /
     Assisted-by / Co-authored-by) > the COMMITTER identity > the AUTHOR identity >
     `unknown` (rendered as NOTHING — a row never claims a worker it cannot prove);
  C  the identity table names the outside apps (Trae, Crush, Longrun, Pi) and the
     operator, and a `users.noreply.github.com` author email gives its GitHub login;
  D  `repogit.commit` STAMPS the worker: a commit made in a worktree with a recorded
     owner gains `Agent: A<n> · session`, while the operator's own checkout adds
     nothing and an explicit `Agent:` in the message always wins;
  E  `log()` carries `actor` for every commit, and the renderer draws the chip.

Run: python3 tests/acceptance/4e96304a31a0_every_commit_names_its_worker_through_a_trailer_or_the_git_identity_table.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="v-4e96304a31a0-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "no-such.db")   # no event log: recovery is empty
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)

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


def git(root, *args, env=None):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["git", "-C", root] + list(args), capture_output=True,
                          text=True, env=e)


# --- A. the trailer parser -------------------------------------------------------
_tr = R._trailers("evo(x): subject\n\nChanges:\n- one\n- two: not a trailer\n\n"
                  "Why: because\nExperiment: evo/x\nAgent: A82 · probe-ab\n"
                  "Co-authored-by: Claude Code\n  and more")
check("A1 the footer keys are read", _tr.get("agent") == "A82 · probe-ab"
      and _tr.get("experiment") == "evo/x" and _tr.get("why") == "because", _tr)
check("A2 a bullet is NOT a trailer", "one" not in _tr and "two" not in _tr, _tr)
check("A3 a continuation line folds into its value",
      _tr.get("co-authored-by") == "Claude Code and more", _tr)

# --- B/C. the resolver -----------------------------------------------------------
_A = R._actor_of
check("B1 an `Agent:` trailer wins and is an AGENT",
      _A("x", "x@y", "x", "x@y", "s\n\nAgent: A82 · probe-ab")["kind"] == "agent"
      and _A("x", "x@y", "x", "x@y", "s\n\nAgent: A82 · probe-ab")["source"] == "trailer",
      _A("x", "x@y", "x", "x@y", "s\n\nAgent: A82 · probe-ab"))
check("B2 `Generated-by:` names an APP (the industry convention)",
      _A("x", "x@y", "x", "x@y", "s\n\nGenerated-by: Claude Code")["kind"] == "app", "")
check("B3 the COMMITTER identity is read before the author",
      _A("jagones84", "a@b.c", "trae-solo-agent", "solo-agent@trae.ai", "s")["label"] == "Trae",
      _A("jagones84", "a@b.c", "trae-solo-agent", "solo-agent@trae.ai", "s"))
check("B4 no trace at all is `unknown` with NO chip",
      _A("Bob", "bob@x.io", "Bob", "bob@x.io", "s")["kind"] == "unknown", "")
check("C1 the table names the outside apps",
      _A("", "", "Crush Engineer", "crush@jagones.local", "")["app"] == "Crush"
      and _A("", "", "longrun", "agent@longrun.local", "")["kind"] == "harness", "")
check("C2 a noreply author email gives its GitHub login",
      _A("someone", "1234+someuser@users.noreply.github.com", "c", "c@d", "")["github"]
      == "someuser", "")
check("C3 the operator resolves to the GitHub account",
      _A("jagones84", "Alabard84@hotmail.com", "jagones84", "Alabard84@hotmail.com",
         "")["github"] == "jagones84", "")

# --- D. commit STAMPS the worker -------------------------------------------------
repo = os.path.join(TMP, "r")
os.makedirs(repo)
git(repo, "init", "-q", "-b", "main")
git(repo, "config", "user.email", "t@t")
git(repo, "config", "user.name", "t")
with open(os.path.join(repo, "f"), "w") as fh:
    fh.write("a\n")
git(repo, "add", "f")
git(repo, "commit", "-qm", "base")
# A recorded owner for THIS tree: the commit must gain the trailer.
with open(os.path.join(os.environ["LONGRUN_DATA_DIR"], "worktree_owners.json"), "w") as fh:
    json.dump({os.path.realpath(repo): "probe-abort"}, fh)
with open(os.path.join(repo, "f"), "w") as fh:
    fh.write("b\n")
git(repo, "add", "f")
res = R.commit(repo, "evo(x): a change")
body = git(repo, "log", "-1", "--pretty=format:%B").stdout
check("D1 a commit in an owned worktree gains `Agent: <owner>`",
      res.get("ok") and "Agent: probe-ab" in body, body)
check("D2 `_commit_actor` names the owner (agent id when known)",
      R._commit_actor(repo).startswith("probe-ab"), R._commit_actor(repo))
# An EXPLICIT trailer is never overwritten.
with open(os.path.join(repo, "f"), "w") as fh:
    fh.write("c\n")
git(repo, "add", "f")
R.commit(repo, "evo(x): explicit\n\nAgent: A1 · architec")
body2 = git(repo, "log", "-1", "--pretty=format:%B").stdout
check("D3 an explicit Agent trailer wins (never doubled)",
      "A1 · architec" in body2 and "probe-ab" not in body2, body2)
# The operator's checkout has NO owner -> no stamp.
bare = os.path.join(TMP, "bare")
os.makedirs(bare)
git(bare, "init", "-q", "-b", "main")
git(bare, "config", "user.email", "t@t")
git(bare, "config", "user.name", "t")
with open(os.path.join(bare, "f"), "w") as fh:
    fh.write("a\n")
git(bare, "add", "f")
R.commit(bare, "plain human commit")
check("D4 an unowned checkout adds NO trailer",
      "Agent:" not in git(bare, "log", "-1", "--pretty=format:%B").stdout, "")

# --- E. the payload + the renderer ----------------------------------------------
lg = R.log(repo, limit=5)
check("E1 `log()` carries an `actor` for every commit",
      bool(lg.get("commits")) and all(c.get("actor") for c in lg["commits"]),
      [c.get("actor") for c in lg.get("commits") or []])
check("E2 the actor of the trailer commit is the agent",
      any((c.get("actor") or {}).get("kind") == "agent" for c in lg["commits"]), lg)
js = read("webui/assets/app/20-git.js")
check("E3 the renderer draws the actor chip on the commit row",
      "function _gitActorChip" in js and "_gitActorChip(c.actor)" in js, "")
css = read("webui/assets/app.css")
check("E4 the chip is styled per kind", ".gitgactor-agent" in css, "")

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
