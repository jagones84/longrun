#!/usr/bin/env python3
"""52c4ff7c3492 — a worktree's OWNER is DATA recorded at creation, not a guess from its path.

Measured 2026-12-07 (operator: *"quindi non hai un tool specifico per git per capire
chi sta lavorando su quale worktree?"*): `git.worktrees` answered `owner:"agent",
session:"", alive:null, orphan:null` for `~/.config/superpowers/worktrees/longrun/
lot-stt-idle-exit`, because `_owner_of` read the PATH — and that path carries the
PROJECT, never the session that opened the tree. The real owner (Master, A8) could
only be recovered by grepping `approvals-v02.json`, which is not a tool answer.

Contract pinned here:
  A `owner_register` records `realpath -> session` and `_owner_of` prefers it over
    the path regex (the regex stays the fallback for trees created before it);
  B an AGENT-style worktree (a path with NO session id) becomes owner=session with
    its recorded session, and its `alive`/`orphan` are then DECIDABLE instead of null;
  C a missing, corrupt or non-dict registry NEVER breaks the report — it degrades to
    the path regex, which is still right about main/agent/session-pathed trees;
  D `evolution.create` records the experiment's owner and `abandon` forgets it, so a
    removed tree never keeps claiming a session;
  E the registry lives in DATA_DIR and NOT inside the worktree: a file in the tree
    would make a fresh experiment read as `dirty` and therefore as a false `orphan`;
  F the git system prompt and the tool description name the registry, so an agent
    knows the ownership comes from data and not only from the path.

Deterministic and offline: throwaway git repos under a temp dir, no server, no model.
Run: python3 tests/acceptance/52c4ff7c3492_worktree_owner_registry.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-v1713-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DATA_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import evolution as EV     # noqa: E402
from longrun.core import repogit as G        # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def sh(*argv, cwd):
    return subprocess.run(["git"] + list(argv), cwd=cwd, capture_output=True, text=True)


def mk_repo(path):
    os.makedirs(path, exist_ok=True)
    sh("init", "-q", "-b", "main", cwd=path)
    sh("config", "user.email", "30050f9555b8@example.com", cwd=path)
    sh("config", "user.name", "30050f9555b8", cwd=path)
    sh("config", "commit.gpgsign", "false", cwd=path)
    with open(os.path.join(path, "f.txt"), "w", encoding="utf-8") as f:
        f.write("a\n")
    sh("add", "f.txt", cwd=path)
    sh("commit", "-q", "-m", "c0", "--no-gpg-sign", cwd=path)
    return path


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


ROOT = mk_repo(os.path.join(TMP, "repo"))
SID = "deadbeef1234"
DATA = os.environ["LONGRUN_DATA_DIR"]
OWNERS = os.path.join(DATA, G.OWNERS_FILE)

# ── A · the registry is the first source, the path the fallback ──────────────
# An AGENT-style tree: the layout the harness uses for `evolve{self:true}`, whose
# path names the PROJECT and never a session id.
agent_wt = os.path.join(TMP, "superpowers", "worktrees", "longrun", "agent-tree")
os.makedirs(os.path.dirname(agent_wt), exist_ok=True)
sh("worktree", "add", "-q", "-b", "lot/agent-tree", agent_wt, cwd=ROOT)

before = {r["branch"]: r for r in G.worktrees_report(ROOT, alive_sids=set())["worktrees"]}
check("A1 before the registry an agent tree is owner=agent with NO session",
      before["lot/agent-tree"]["owner"] == "agent"
      and before["lot/agent-tree"]["session"] == "",
      before["lot/agent-tree"])
check("A2 and therefore its alive/orphan are undecidable (null, never a guess)",
      before["lot/agent-tree"]["alive"] is None
      and before["lot/agent-tree"]["orphan"] is None)

check("A3 owner_register records the realpath -> session",
      G.owner_register(agent_wt, SID) is True
      and G.owners_load().get(os.path.realpath(agent_wt)) == SID,
      G.owners_load())

# uncommitted work FIRST: `orphan` is "a dead owner that LEFT something", so the tree
# must hold a change before the row can be an orphan at all.
with open(os.path.join(agent_wt, "dirty.txt"), "w", encoding="utf-8") as f:
    f.write("uncommitted\n")
after = {r["branch"]: r for r in G.worktrees_report(ROOT, alive_sids=set())["worktrees"]}
check("A4 the registry WINS over the path: owner=session with the recorded id",
      after["lot/agent-tree"]["owner"] == "session"
      and after["lot/agent-tree"]["session"] == SID,
      after["lot/agent-tree"])
check("A5 a dead owner with work left is now a DECIDABLE orphan",
      after["lot/agent-tree"]["orphan"] is True and after["lot/agent-tree"]["alive"] is False,
      after["lot/agent-tree"])

live = {r["branch"]: r for r in G.worktrees_report(ROOT, alive_sids={SID})["worktrees"]}
check("B1 a LIVE session id flips the same tree to alive=true and orphan=false",
      live["lot/agent-tree"]["alive"] is True and live["lot/agent-tree"]["orphan"] is False,
      live["lot/agent-tree"])
check("B2 the registry does not touch the dirty count (data never hides work)",
      live["lot/agent-tree"]["dirty"] == 1, live["lot/agent-tree"]["dirty"])

# ── C · a broken registry degrades, it never breaks the table ───────────────
for label, payload in (("missing", None),
                       ("corrupt", "not json at all"),
                       ("not-a-dict", "[1, 2, 3]"),
                       ("garbage-values", json.dumps({"/x": None, "/y": "  ", "/z": 5}))):
    if payload is None:
        try:
            os.unlink(OWNERS)
        except OSError:
            pass
    else:
        with open(OWNERS, "w", encoding="utf-8") as f:
            f.write(payload)
    try:
        rep = G.worktrees_report(ROOT, alive_sids=set())
        rows = {r["branch"]: r for r in rep["worktrees"]}
        ok = (rows["main"]["owner"] == "main"
              and rows["lot/agent-tree"]["owner"] == "agent")   # fallback regex
    except Exception as e:                                       # noqa: BLE001
        ok, rows = False, "raised %r" % (e,)
    check("C %s registry: the report still answers (path fallback)" % label, ok, rows)

# ── D · create records, abandon forgets ────────────────────────────────────
WS = mk_repo(os.path.join(TMP, "ws"))
made = EV.create("owner-probe", self_flag=False, repo=WS, sess="cafe12345678")
check("D1 evolve.create records the session that asked for the experiment",
      made.get("ok") is True
      and G.owners_load().get(os.path.realpath(made.get("path") or "")) == "cafe12345678",
      (made, G.owners_load()))
made_rows = {r["branch"]: r for r in
             G.worktrees_report(WS, alive_sids={"cafe12345678"})["worktrees"]}
check("D2 the fresh experiment reads owner=session, alive=true",
      made_rows.get("evo/owner-probe", {}).get("owner") == "session"
      and made_rows.get("evo/owner-probe", {}).get("session") == "cafe12345678"
      and made_rows.get("evo/owner-probe", {}).get("alive") is True,
      made_rows.get("evo/owner-probe"))
gone = EV.abandon("owner-probe", self_flag=False, repo=WS, sess="cafe12345678")
check("D3 abandon drops the row: a removed tree never keeps claiming a session",
      gone.get("ok") is True
      and os.path.realpath(made.get("path") or "") not in G.owners_load(),
      (gone, G.owners_load()))
check("D4 and owner_forget on an unknown path is a quiet False, not a crash",
      G.owner_forget(os.path.join(TMP, "nowhere-at-all")) is False)

# ── E · the registry lives in DATA_DIR, never inside the worktree ──────────
check("E1 the registry file is under DATA_DIR",
      os.path.exists(OWNERS) and os.path.dirname(OWNERS) == os.path.realpath(DATA))
check("E2 no registry file is ever written INSIDE a worktree",
      not os.path.exists(os.path.join(agent_wt, G.OWNERS_FILE))
      and not [f for f in os.listdir(agent_wt) if "worktree_owners" in f],
      os.listdir(agent_wt))
check("E3 owner_register with no session (or no path) records nothing",
      G.owner_register(agent_wt, "") is False and G.owner_register("", SID) is False)

# ── F · the PROMPT names the registry (operator: add it to the git prompts) ─
import _prompt_source  # noqa: E402 — prose pins
# The prose pins read the PROMPT, not a path: `prompt_text()` returns agent.py
# + prompts.py, so the rule is found wherever the split put it (2026-12-08).
AGENT = _prompt_source.prompt_text()
REG = read("src/longrun/tools/registry.py")
AGENT_LOW = AGENT.lower()
DESC = REG.split('"git.worktrees": (')[1][:1200].lower()
check("F1 the git workflow prompt says ownership comes from the REGISTRY",
      "owner registry" in AGENT_LOW and "`git.worktrees`" in AGENT)
check("F2 the tool description explains where the owner of an agent tree comes from",
      "registry" in DESC and "worktree_owners.json" in DESC, DESC[:200])
# 2026-12-12 (operator: "di chi e la colpa?"): `data/worktree_owners.json` reads
# REPO-relative, and the repo HAS its own `data/` folder that does NOT hold the
# registry — the citation check flagged a file not at the named location. The prose
# must name the data home and never the ambiguous form, or an agent goes looking in
# the wrong `data/`.
check("F3 the description names the DATA HOME, never a repo-relative data/ path",
      "data home" in DESC and "data/worktree_owners.json" not in DESC, DESC[:200])

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
