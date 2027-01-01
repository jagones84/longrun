#!/usr/bin/env python3
"""41c9a20a545c — a worktree created through the harness API ALWAYS has an owner row.

autodebug 20270101-0534 (measured 2027-01-01 05:34, Telegram): the harness raised
`evo/pin-repin-tooling: 1 uncommitted file(s) with NO registered owner` for a tree a
LIVE session (A43) was committing into. `worktree_owners.json` held 2 rows for 3 live
worktrees and its mtime was EARLIER than the worktree's creation: the create wrote
nothing.

Mechanism: `evolution.create` recorded `_sess = (_active() or {}).get("session")` and
`repogit.owner_register(path, session)` answers False and writes NOTHING on an empty
session. So EVERY tree created by a caller that carried no session id fell back to the
PATH, and a superpowers-path tree then read `agent · "" · source=path` — "unregistered
worktree" — which is an invitation to salvage work a live owner is writing.

Contract pinned here:
  A a create() with NO session at all still leaves the new worktree path as a KEY of
    the owners registry (the row is written; silence is the bug);
  B when the creating session IS recoverable the row carries the TRUE session: the
    LIVE turn on the calling thread, the one in-flight turn of this process, or the
    CLI's current-session pointer — never a guess and never a blank;
  C the REUSE path (a branch that already exists) registers too: it hands back the
    same tree, so it must not be the one branch of create that stays silent;
  D the guard is NOT neutered: a tree git created behind the harness's back (a raw
    `git worktree add`, a superpowers path nobody recorded) still reports
    owner=agent and still raises the `unowned-wip` warning when it holds work, and
    `owner_register(path, "")` still refuses — the API opts in explicitly;
  E a created-but-unattributed row is NOT an invented session: it never claims a
    live owner and never reads as "unregistered worktree".

Deterministic and offline: throwaway git repos under a temp dir, no server, no model.
Run: python3 tests/acceptance/41c9a20a545c_a_worktree_created_through_the_harness_api_always_registers_an_owner_even_when_the_caller_carries_no_session.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="sf-owner-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    # FORCE, never setdefault: a battery runner that presets LONGRUN_DATA_DIR would
    # otherwise leave this pin writing INFLIGHT/CLI_STATE into a dir `repogit` (which
    # resolves the env at CALL time) does not read — the check would pass on its own
    # file and prove nothing.
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DATA_DIR"):
    os.makedirs(os.environ["LONGRUN_" + _k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import evolution as EV     # noqa: E402
from longrun.core import repogit as G        # noqa: E402
from longrun.core import events as EVLOG     # noqa: E402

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
    sh("config", "user.email", "41c9a20a545c@example.com", cwd=path)
    sh("config", "user.name", "41c9a20a545c", cwd=path)
    sh("config", "commit.gpgsign", "false", cwd=path)
    with open(os.path.join(path, "f.txt"), "w", encoding="utf-8") as f:
        f.write("a\n")
    sh("add", "f.txt", cwd=path)
    sh("commit", "-q", "-m", "c0", "--no-gpg-sign", cwd=path)
    return path


WS = mk_repo(os.path.join(TMP, "ws"))
DATA = os.environ["LONGRUN_DATA_DIR"]
INFLIGHT = os.path.join(DATA, "inflight_turns.json")
CLI_STATE = os.path.join(DATA, "cli_session.json")

# ── A · a create with NO session still leaves a registry row ────────────────
made = EV.create("no-sess-probe", self_flag=False, repo=WS, sess="")
real_new = os.path.realpath(made.get("path") or "")
owners = G.owners_load()
check("A1 create() with an EMPTY session still leaves the tree a KEY of the registry",
      made.get("ok") is True and real_new and real_new in owners,
      (made, owners))
check("A2 the row is NOT a blank and NOT an invented session id",
      bool(str(owners.get(real_new) or "").strip())
      and owners.get(real_new) == G.CREATOR_UNRESOLVED,
      owners.get(real_new))

row = {r["branch"]: r for r in G.worktrees_report(WS, alive_sids=set())["worktrees"]}.get(
    "evo/no-sess-probe") or {}
check("E1 the unattributed row never claims a live owner",
      row.get("owner") == "created" and row.get("alive") is None
      and row.get("orphan") is None, row)
check("E2 and its label never reads as `unregistered worktree`",
      "unregistered" not in str(row.get("owner_label") or "").lower(), row.get("owner_label"))

# ── C · the REUSE path registers too ────────────────────────────────────────
G.owner_forget(real_new)
again = EV.create("no-sess-probe", self_flag=False, repo=WS, sess="")
check("C1 re-creating an existing experiment (reuse) re-registers the owner row",
      again.get("ok") is True and again.get("reused") is True
      and real_new in G.owners_load(), (again, G.owners_load()))

# A row that ALREADY names a real session is that tree's owner: the reuse path must
# not downgrade it to a later caller's derived id (evolve.review finding on create()).
G.owner_register(real_new, "owner0000aaaa")
EV.create("no-sess-probe", self_flag=False, repo=WS, sess="intruder9999")
check("C2 reuse NEVER downgrades an existing session row to another caller",
      G.owners_load().get(real_new) == "owner0000aaaa", G.owners_load().get(real_new))

# ── B · the creator session is recovered when it exists, never guessed ──────
EVLOG.set_turn_event_context("f00dface1234", "turn-1")
try:
    made_t = EV.create("turn-probe", self_flag=False, repo=WS, sess="")
finally:
    EVLOG.set_turn_event_context(None, None)
real_t = os.path.realpath(made_t.get("path") or "")
check("B1 the LIVE turn on the calling thread names the creator of the tree",
      made_t.get("ok") is True and G.owners_load().get(real_t) == "f00dface1234",
      (made_t, G.owners_load().get(real_t)))
trow = {r["branch"]: r for r in
        G.worktrees_report(WS, alive_sids={"f00dface1234"})["worktrees"]}.get(
            "evo/turn-probe") or {}
check("B2 and the table then answers owner=session + alive=true for it",
      trow.get("owner") == "session" and trow.get("session") == "f00dface1234"
      and trow.get("alive") is True, trow)

with open(INFLIGHT, "w", encoding="utf-8") as f:
    json.dump({"aa11bb22cc33": {"ts": round(time.time(), 3), "pid": os.getpid(),
                                "started_ts": round(time.time(), 3), "turn": 1}}, f)
made_i = EV.create("inflight-probe", self_flag=False, repo=WS, sess="")
check("B3 the ONE turn in flight in THIS process names the creator",
      made_i.get("ok") is True
      and G.owners_load().get(os.path.realpath(made_i.get("path") or "")) == "aa11bb22cc33",
      (made_i, G.owners_load()))
os.unlink(INFLIGHT)

with open(CLI_STATE, "w", encoding="utf-8") as f:
    json.dump({"session": "c11c11c11c11", "ts": time.time()}, f)
made_c = EV.create("cli-probe", self_flag=False, repo=WS, sess="")
check("B4 the CLI current-session pointer names the creator when nothing is in flight",
      made_c.get("ok") is True
      and G.owners_load().get(os.path.realpath(made_c.get("path") or "")) == "c11c11c11c11",
      (made_c, G.owners_load()))
os.unlink(CLI_STATE)

with open(CLI_STATE, "w", encoding="utf-8") as f:
    json.dump({"session": "d22d22d22d22", "ts": time.time()}, f)
made_e = EV.create("explicit-probe", self_flag=False, repo=WS, sess="explicit999")
check("B5 an EXPLICIT session always wins over every derivation",
      made_e.get("ok") is True
      and G.owners_load().get(os.path.realpath(made_e.get("path") or "")) == "explicit999",
      (made_e, G.owners_load()))
os.unlink(CLI_STATE)

# ── D · the guard is NOT neutered for a tree nobody created through the API ─
raw = os.path.join(TMP, "superpowers", "worktrees", "longrun", "raw-tree")
os.makedirs(os.path.dirname(raw), exist_ok=True)
sh("worktree", "add", "-q", "-b", "raw/tree", raw, cwd=WS)
with open(os.path.join(raw, "g.txt"), "w", encoding="utf-8") as f:
    f.write("uncommitted\n")
rep = G.worktrees_report(WS, alive_sids=set())
rawrow = {r["branch"]: r for r in rep["worktrees"]}.get("raw/tree") or {}
check("D1 a raw git worktree add is STILL absent from the registry",
      os.path.realpath(raw) not in G.owners_load(), G.owners_load())
check("D2 and STILL reads owner=agent with no session (nothing was invented)",
      rawrow.get("owner") == "agent" and rawrow.get("session") == ""
      and rawrow.get("owner_source") == "path", rawrow)
check("D3 and it STILL raises `unowned-wip` for the work it holds",
      "unowned-wip" in [w["kind"] for w in rep["warnings"]
                        if (w.get("path") or "") == os.path.realpath(raw)],
      rep.get("warnings"))
check("D4 owner_register(path, '') still refuses — the API opts in explicitly",
      G.owner_register(raw, "") is False
      and os.path.realpath(raw) not in G.owners_load())

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
