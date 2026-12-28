#!/usr/bin/env python3
"""Durable goal object (G-1): a `/goal` that outlives the turn that started it.

Longrun's `/goal` used to be a PER-REQUEST flag: the chat handler read
`mode=goal` and passed `goal_started=time.time()` into the loop, so the goal
existed only while that HTTP request was streaming (`core/httpapi.py:2074`,
`:2230`, `:2380`). Closing the tab, restarting the service, or wanting to pause
and come back later had no object to act on: there was nothing to pause, resume,
edit or delete. This module is that object.

One owner per fact:

* the OBJECTIVE (what to achieve, and whether it is active) lives here;
* the PLAN (steps and their evidence) stays in `plan.taskgraph`;
* completion is NOT a stored opinion — `progress()` reads the graph, so the bar
  can never say "done" while steps are still open, and a restart cannot
  resurrect a finished goal as active.

The record is small and human-readable, stored beside the other user state:

    {"session", "objective", "status", "created", "updated", "turns",
     "stopped"?, "note"?}

`status` is one of `active`, `paused`, `completed`. There is no `deleted`
status: deleting removes the record, so a deleted goal cannot be resumed by a
stale client.
"""
import os
import re
import time

from longrun.util import paths
from longrun.util.fswrite import write_json

STATUSES = ("active", "paused", "completed")
MAX_OBJECTIVE = 8000


def _dir():
    """`<data>/goals` — one JSON file per session (2d08bad6d39f: the ONE anchor)."""
    return paths.GOALS_DIR


def _safe(session_id):
    """A filesystem-safe session token (never a path escape)."""
    out = "".join(c for c in str(session_id or "") if c.isalnum() or c in "-_").strip("-.")
    return out[:96]


def path(session_id):
    """Absolute path of one session's goal record."""
    return os.path.join(_dir(), _safe(session_id) + ".json")


def load(session_id):
    """The goal record for `session_id`, or None (missing/corrupt = no goal)."""
    if not _safe(session_id):
        return None
    try:
        import json
        with open(path(session_id), "r", encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) and got.get("session") else None


def save(rec):
    """Persist one record (stamping `updated`) and return it."""
    rec["updated"] = round(time.time(), 3)
    os.makedirs(_dir(), exist_ok=True)
    write_json(path(rec.get("session")), rec)
    return rec


def _sync_graph(session_id, objective):
    """Mirror an EDITED/RESUMED objective onto the existing plan goal.

    The plan panel renders the graph's own `goal`, so letting the two disagree
    would show two different objectives for one task. Only an existing graph is
    touched: an empty plan is not a goal, and this module never authors steps.
    """
    if not objective:
        return
    try:
        from longrun.plan import taskgraph
        graph = taskgraph.load(session_id)
        if isinstance(graph, dict) and graph.get("goal") != objective:
            graph["goal"] = objective
            taskgraph.save(graph)
    except Exception:  # noqa: BLE001 — a goal edit must never fail on the graph
        pass


def can_start(session_id):
    """(ok, reason) — may a goal turn start for this session right now?"""
    rec = load(session_id)
    if not rec:
        return True, ""
    if rec.get("status") == "paused":
        return False, "the goal is paused: resume it before continuing"
    return True, ""


def start(session_id, objective=""):
    """Begin (or continue) the goal for this session and count the turn.

    A paused goal is NOT silently reactivated here — `can_start` refuses first,
    and a resume is an explicit operator action. Starting over a COMPLETED goal
    is a new goal: the objective is replaced and the counters restart — UNLESS the
    completion no longer holds (the plan reopened), in which case it is the SAME
    goal continuing and only the turn counter moves.
    """
    objective = str(objective or "").strip()[:MAX_OBJECTIVE]
    rec = load(session_id) or {}
    reopened = (rec.get("status") == "completed"
                and not progress(session_id).get("complete"))
    if rec.get("status") not in ("active", "paused") and not reopened:
        rec = {"session": session_id, "created": round(time.time(), 3), "turns": 0,
               "objective": objective, "status": "active", "auto_rounds": 0}
    else:
        if objective:
            rec["objective"] = objective
            rec["auto_rounds"] = 0
        rec["status"] = "active"
    rec["turns"] = int(rec.get("turns") or 0) + 1
    rec.pop("stopped", None)
    rec.pop("note", None)
    return save(rec)


def pause(session_id, note=""):
    """Pause an ACTIVE goal (None when there is nothing active to pause)."""
    rec = load(session_id)
    if not rec or rec.get("status") != "active":
        return None
    rec["status"] = "paused"
    if note:
        rec["note"] = str(note)[:400]
    return save(rec)


def resume(session_id):
    """Reactivate a PAUSED goal — or a COMPLETED one whose plan reopened (None).

    A completed goal whose plan still has open steps is not really done; the bar
    shows it as `reopened` and the operator can put it back to work with the same
    button that resumes a paused one.
    """
    rec = load(session_id)
    if not rec:
        return None
    # A completed goal whose plan was EMPTIED (0 nodes) is also resumable: the
    # todo list was replaced, which is not proof the goal reopened (2026-12-12).
    _prog = progress(session_id)
    if (rec.get("status") == "completed" and not _prog.get("complete")
            and int(_prog.get("total") or 0) > 0):
        rec["status"] = "active"
        rec["auto_rounds"] = 0
        rec.pop("note", None)
        rec.pop("stopped", None)
        return save(rec)
    if rec.get("status") == "completed" and int(_prog.get("total") or 0) == 0:
        rec["status"] = "active"
        rec["auto_rounds"] = 0
        rec.pop("note", None)
        rec.pop("stopped", None)
        return save(rec)
    if rec.get("status") != "paused":
        return None
    rec["status"] = "active"
    rec["auto_rounds"] = 0
    rec.pop("note", None)
    rec.pop("stopped", None)
    rec = save(rec)
    _sync_graph(session_id, rec.get("objective"))
    return rec


def edit(session_id, objective):
    """Replace the objective of an existing goal (None when it does not exist)."""
    text = str(objective or "").strip()[:MAX_OBJECTIVE]
    rec = load(session_id)
    if not rec or not text:
        return None
    rec["objective"] = text
    rec["auto_rounds"] = 0
    rec = save(rec)
    _sync_graph(session_id, text)
    return rec


def complete(session_id, reason=""):
    """Mark an existing goal as completed (None when there is no goal).

    Unconditional setter BY DESIGN: a claim over a non-empty incomplete plan
    is reported "reopened" by status(); the VERIFIER paths (verify() +
    httpapi.goal_verified) are what must never produce verified/completed
    with steps=0 or complete=False (2026-12-28).
    """
    rec = load(session_id)
    if not rec:
        return None
    rec["status"] = "completed"
    rec["stopped"] = str(reason or "goal complete")[:400]
    return save(rec)


def delete(session_id):
    """Remove the record entirely (True when a record existed)."""
    existed = os.path.isfile(path(session_id))
    try:
        os.remove(path(session_id))
    except OSError:
        return False
    return existed


def progress(session_id):
    """Steps done/open from the PLAN — computed, never copied into the record.

    Only ACTIONABLE steps count (2026-11-02, operator report): a step that was
    cancelled or superseded is not work the goal is still accountable for, so it
    must not sit in the denominator nor be reported as "open". The bar used to read
    `13/19 steps · 6 open` for a plan where 4 steps had been deliberately
    superseded — the operator read that as "13 of 19 done, 6 to go" and could not
    tell the goal was actually finished except for the struck ones.

    `steps` = done + open (the actionable set), `struck` = cancelled + superseded
    (kept for display only), `total` = every node of the current plan, and
    `unproven` = steps marked `done` that carry NO evidence. A `done` node without
    evidence is not work the harness can count (see `taskgraph.goal_complete`), so
    `open == 0 and unproven > 0` is the state that used to be reported as
    "0/N steps still open" — a contradiction the operator would read as a bug.
    """
    out = {"steps": 0, "open": 0, "done": 0, "struck": 0, "unproven": 0,
           "total": 0, "complete": False}
    try:
        from longrun.plan import taskgraph
        graph = taskgraph.load(session_id)
        if isinstance(graph, dict):
            nodes = taskgraph.plan_nodes(graph)
            out["total"] = len(nodes)
            out["done"] = sum(1 for n in nodes if n.get("status") == "done")
            out["open"] = sum(1 for n in nodes
                              if n.get("status") in taskgraph.OPEN_STATUSES)
            out["struck"] = sum(1 for n in nodes
                                if n.get("status") in ("cancelled", "superseded"))
            out["unproven"] = sum(1 for n in nodes
                                  if n.get("status") == "done"
                                  and not taskgraph.has_evidence(n))
            out["steps"] = out["done"] + out["open"]
            out["complete"] = bool(taskgraph.goal_complete(graph))
    except Exception:  # noqa: BLE001 — progress is a read-out, never a blocker
        pass
    return out


# --------------------------------------------------------------- verification --
#
# A GOAL is not the todo list. Closing every todo is the agent's CLAIM that it is
# done; the harness decides that claim INDEPENDENTLY, the way the current harness
# literature does it (VeriHarness 2026 turns the model into an agentic verifier
# with evidence tools; "harness theory" pins a contract and combines evidence from
# an authority that can OBSERVE the failure mode):
#
#   L1 acceptance  — the configured `verifier.command` really runs in the goal's
#                    workspace; its exit code is the authority (deterministic).
#   L2 artefacts   — every DONE step that cites a source path must have that path
#                    actually present in the workspace (the claim is checkable).
#                    (2026-12-12: only citations that CLAIM a path are judged — a
#                    command/fact is not a missing file.)
#   L3 judge       — a separate model reads the OBJECTIVE and recorded plan
#                    evidence (never the worker's final answer) and lists what
#                    the objective asks for that it cannot find evidence of.
#
# A goal needs at least one independent pass: the configured acceptance command
# and/or the separate goal judge. Plan evidence and existing paths alone are not
# enough to turn an agent's claim into success. The verdict is stored on the
# record and refreshed after every run.

GOAL_VERIFY_DEFAULTS = {"judge": True, "judge_model": "", "acceptance": True,
                        "max_auto_rounds": 10}


def verify_config():
    """Effective `goal_verify` config from config/tools.yaml (plus defaults)."""
    try:
        from longrun.tools.registry import section_config
        return section_config("goal_verify", dict(GOAL_VERIFY_DEFAULTS))
    except Exception:  # noqa: BLE001 — a config hiccup must not block verification
        return dict(GOAL_VERIFY_DEFAULTS)


def _workspace_of(session_id):
    try:
        from longrun.memory import rules, stores
        sess = stores.load_session(session_id)
        return rules.resolve_workspace(sess)
    except Exception:  # noqa: BLE001
        return None


# 2026-12-12: `sources[].path` is filled by the MODEL, and a step legitimately cites a
# COMMAND or a FACT ("git log -1 --format=…", "self.info version 1.3.1+g…",
# "systemctl --user show … ActiveEnterTimestamp=17:02") at least as often as a file.
# Judging every citation as a filesystem path made such a goal PERMANENTLY
# unverifiable: the artefact layer reported "not found" for strings that were never
# paths, which also blocked the judge (`verify` only runs the judge with no artefact
# gap). A citation is judged ONLY when it really CLAIMS a path.
_LINE_REF_RE = re.compile(r"(:[0-9]+(-[0-9]+)?|#L[0-9]+(-[0-9]+)?)$")


def _path_candidate(raw):
    """The path a citation CLAIMS, or "" when it does not claim one.

    Existence is checked FIRST, so a real file wins even if its name has a space.
    Otherwise a string must LOOK like a path to be judged: no newlines, no shell
    flags (`-x` / `--flag`), no pipes / redirects / globs, and no several words.
    A trailing `:12` / `:12-30` / `#L12` line reference is stripped, because the
    evidence names a LINE INSIDE a file, not a file called `x.yaml:46-47`.
    """
    s = str(raw or "").strip().strip("`\"'")
    if not s or any(ch in s for ch in "\n\r\t"):
        return ""
    s = _LINE_REF_RE.sub("", s).strip()
    if not s:
        return ""
    # 2026-12-12 (operator, session `architect`): a citation written `~/…` names a
    # REAL file under $HOME, but the string was neither absolute nor existing, so it
    # fell through to the workspace join below and `_check_artifacts` reported a
    # file that exists as "not found" — the goal could never verify. Expand `~`
    # HERE, where the claim is decided, so every caller gets the real absolute path.
    s = os.path.expanduser(s)
    if os.path.isabs(s) or os.path.exists(s):
        return s
    # 2026-12-13 (operator, `telegram` goal): a citation `refs/notes/longrun@<sha>`
    # names a GIT OBJECT (a note attached to a commit), never a file path. The
    # class-1b shape test below could not exclude it, so `_check_artifacts`
    # reported a git citation as a file "not found" — the goal re-failed the
    # same line on every round (same defect family as the `~/…` fix below).
    if "@" in s:
        return ""
    if any(ch in s for ch in "|><;&$*?()[]{},"):
        return ""
    if re.search(r"(^|\s)-{1,2}\w", s):      # a flag ⇒ a command, not a path
        return ""
    if len(s.split()) > 1:                   # several words ⇒ prose, not a path
        return ""
    if ("/" in s) or ("\\" in s):
        return s
    _, ext = os.path.splitext(s)
    return s if (ext and len(ext) <= 6) else ""


def _check_artifacts(session_id, ws):
    """L2: every source a DONE step cites must exist in the workspace.

    Returns (ok, missing[]). Paths that are absolute are checked as-is; relative
    paths are resolved against the workspace. Only `sources[].path` is judged —
    it is the part of an evidence entry that names a real artefact. A citation
    that does not CLAIM a path (a command, a fact, a sentence) is not judged.
    """
    missing = []
    try:
        from longrun.plan import taskgraph
        graph = taskgraph.load(session_id) or {}
        nodes = taskgraph.plan_nodes(graph)
    except Exception:  # noqa: BLE001
        return True, missing
    for node in nodes:
        if node.get("status") != "done":
            continue
        for entry in (node.get("evidence") or []):
            if entry.get("superseded"):
                continue
            for src in (entry.get("sources") or []):
                raw = str((src or {}).get("path") or "").strip()
                claim = _path_candidate(raw)
                if not claim:
                    # Not a path claim (a command, a fact, a sentence): it is evidence
                    # of something else and must never be reported as a missing file.
                    continue
                cand = claim if os.path.isabs(claim) else os.path.join(ws or "", claim)
                if not os.path.exists(cand):
                    missing.append("%s cites %s (not found)" % (node.get("id"), raw))
    return (not missing), missing


def _check_acceptance(session_id, ws, cfg):
    """L1: run the configured verifier command in the goal's workspace."""
    if not cfg.get("acceptance", True):
        return None
    try:
        from longrun.plan import verify as verify_mod
        c = verify_mod.cfg()
        cmd = str(c.get("command") or "").strip()
        if not c.get("enabled") or not cmd:
            return None
    except Exception:  # noqa: BLE001
        return None
    if not ws:
        return {"ok": None, "command": cmd,
                "error": "the goal workspace could not be resolved"}
    try:
        from longrun.tools import sandbox
        res = sandbox.run(cmd, run_id=session_id, workspace=ws,
                          timeout=int(c.get("timeout_secs") or 120))
        ok = res.get("exit_code") == 0
        return {"ok": bool(ok), "command": cmd, "exit_code": res.get("exit_code"),
                "output": (res.get("stdout") or "")[-1500:]}
    except Exception as exc:  # noqa: BLE001 — a broken check is "unknown", not "pass"
        return {"ok": None, "command": cmd, "error": str(exc)[:300]}


# How many paths the judge's inventory may carry in total, and how many per
# directory. The pair is what keeps the view BOUNDED without making it BLIND.
JUDGE_INVENTORY_MAX = 600
JUDGE_INVENTORY_PER_DIR = 12
# Trees that are never evidence: a VCS store, installed deps, bytecode, venvs.
# Skipping them is not an optimisation — `node_modules` alone can hold more
# files than every source tree together, and a global budget spent there is a
# judge that never reaches `config/` or `webui/`.
JUDGE_INVENTORY_SKIP = frozenset({
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".idea", ".sessions",
})


def _cited_paths(session_id):
    """Every source path the recorded plan evidence cites, in order.

    These are the files the judge is being asked to rule on. The artefact layer
    has already checked that they exist; excluding them from the judge's view
    because a bounded walk did not happen to reach them is the bug this feeds.
    """
    cited = []
    try:
        from longrun.plan import taskgraph
        graph = taskgraph.load(session_id) or {}
        for node in taskgraph.plan_nodes(graph):
            for entry in (node.get("evidence") or []):
                if entry.get("superseded"):
                    continue
                for src in (entry.get("sources") or []):
                    p = str((src or {}).get("path") or "").strip()
                    if p and p not in cited:
                        cited.append(p)
    except Exception:  # noqa: BLE001 — no plan, no citations
        return []
    return cited


def _judge_file_inventory(ws, limit=None, must_include=()):
    """The workspace view the judge sees: bounded, but reaching every tree.

    2026-12-12: the budget used to be 200 entries counted GLOBALLY across one
    `os.walk`. Since the walk descends in directory order, `src/Matrix/` (14
    sub-directories here) ate the whole budget before `config/` and `webui/`
    were ever entered — measured on the real checkout: `config/ present:
    False`, `webui/ present: False`. The judge then reported real files as
    "not present" and a goal could never verify, however complete the work.

    Two bounds replace the one global bound:
      - JUDGE_INVENTORY_PER_DIR caps how many names ONE directory contributes,
        so no single dense folder can starve its siblings;
      - JUDGE_INVENTORY_MAX caps the total, so the payload stays a summary.
    Directories are visited BREADTH-FIRST, which is what makes the per-tree
    guarantee hold: every top-level tree is entered before any deep subtree is
    exhausted. Build/VCS noise is skipped, never merely out-competed.
    """
    cap = JUDGE_INVENTORY_MAX if limit is None else max(1, int(limit))
    out = []
    if not ws:
        return out
    # CITED PATHS FIRST. A bounded sample can never be trusted to contain the
    # very files the judge must rule on — asking it to find them in a sample is
    # what made it answer "not present" about files that exist. The artefact
    # layer already proved these exist on disk, so promoting them costs nothing
    # and removes the failure mode entirely: a cited path the walk did not
    # reach is still in the judge's view.
    seen = set()
    for rel in must_include or ():
        rel = str(rel or "").strip()
        if not rel:
            continue
        try:
            norm = os.path.relpath(os.path.abspath(os.path.join(ws, rel)), ws)
        except (OSError, ValueError):
            continue
        if norm in seen:
            continue
        seen.add(norm)
        out.append(norm)
    try:
        queue = [(ws, 0)]
        while queue and len(out) < cap:
            root, depth = queue.pop(0)
            try:
                entries = sorted(os.scandir(root), key=lambda e: e.name)
            except OSError:
                continue
            names = [e for e in entries if e.is_file(follow_symlinks=False)]
            for e in names[:JUDGE_INVENTORY_PER_DIR]:
                if len(out) >= cap:
                    break
                out.append(os.path.relpath(e.path, ws))
            for e in entries:
                try:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if e.name in JUDGE_INVENTORY_SKIP:
                    continue
                queue.append((e.path, depth + 1))
    except Exception:  # noqa: BLE001 — a judge with no inventory is not a crash
        pass
    return out


def _check_judge(objective, ws, missing, cfg, session_id):
    """L3: an independent model judgement over the OBJECTIVE + artefacts only."""
    try:
        from longrun.plan import judge as _judge
        from longrun.model import providers, routing
    except Exception:  # noqa: BLE001
        return None
    # A bounded inventory: the arbiter sees WHAT EXISTS, never the agent's story.
    # The CITED paths lead it, so a bounded sample can never hide a file the
    # evidence names. `missing` already carries the artefact-layer gap list.
    files = _judge_file_inventory(ws, must_include=_cited_paths(session_id))
    evidence = []
    try:
        from longrun.plan import taskgraph
        graph = taskgraph.load(session_id) or {}
        for node in taskgraph.plan_nodes(graph):
            for entry in (node.get("evidence") or []):
                if entry.get("superseded"):
                    continue
                source_paths = [
                    str((src or {}).get("path") or "")
                    for src in (entry.get("sources") or [])
                    if str((src or {}).get("path") or "").strip()
                ]
                kind = ("observed" if entry.get("observed") else
                        "claim" if entry.get("claim") else "evidence")
                evidence.append(
                    "- %s [%s; %s]: %s"
                    % (str(node.get("label") or node.get("id") or "step")[:160],
                       str(node.get("status") or "open"), kind,
                       str(entry.get("text") or "")[:500]
                       + (("; sources: " + ", ".join(source_paths[:4]))
                          if source_paths else "")))
            if len(evidence) >= 40:
                break
    except Exception:  # noqa: BLE001
        evidence = []
    # The judge sees structured step evidence and cited paths, not the worker's
    # private reasoning. Keep the payload bounded and label model-written claims.
    prompt = (
        "You are an INDEPENDENT verifier. You do NOT see the worker's reasoning or "
        "its final answer; judge the objective against the recorded evidence and "
        "workspace artefacts. A step marked done is not itself proof.\n"
        "OBJECTIVE:\n%s\n\nARTEFACTS PRESENT IN THE WORKSPACE (paths):\n%s\n\n"
        "PLAN EVIDENCE:\n%s\n\n"
        "Deterministic checks already FAILED on:\n%s\n\n"
        "Return STRICT JSON only: {\"achieved\": true|false, \"missing\": [\"...\"]}. "
        "`achieved` is true ONLY if the objective is satisfied by what is actually "
        "present; otherwise list, concretely, what the objective asks for that you "
        "cannot find evidence of. Do not be charitable."
        % (str(objective or "")[:4000],
           "\n".join(files[:200])[:6000],
           "\n".join(evidence[:40])[:8000] or "(no plan evidence)",
           "\n".join(missing) if missing else "(none)")
    )
    try:
        explicit = str(cfg.get("judge_model") or "").strip()
        if explicit:
            models = [explicit]
        else:
            models = [str(x) for x in (routing.model_chain("subagent") or []) if x]
            default = providers.default_ref()
            if default and default not in models:
                models.append(default)
    except Exception:  # noqa: BLE001
        models = []
    if not models:
        models = [None]
    # ONE shared judge call (`plan/judge.py`) — the same mechanism the per-turn
    # verifier (`plan/turn_verify.py`) uses, so the two can never drift apart.
    for model in models:
        got = _judge.ask_json(prompt, model)
        if got is None or "_raw" in got:
            continue
        return {"ok": bool(got.get("achieved")), "missing": got.get("missing") or [],
                "model": model}
    return None


def verify(session_id, model=None, persist=True, judge=None):
    """INDEPENDENT verification of a goal (see the module note above).

    Returns a verdict dict and (by default) stores it on the record as
    `verification`, so the UI and the next turn see the same truth.
    """
    rec = load(session_id)
    cfg = verify_config()
    if judge is not None:
        cfg["judge"] = bool(judge)
    if model:
        cfg["judge_model"] = model
    ws = _workspace_of(session_id)
    plan = progress(session_id)
    checks, missing = [], []

    if not plan["complete"]:
        if not plan["steps"]:
            missing.append("no plan exists for this goal — nothing was executed")
        elif plan["open"]:
            missing.append("the plan is not complete: %d/%d steps still open"
                           % (plan["open"], plan["steps"]))
        elif plan.get("unproven"):
            # `open == 0` but not complete: the steps say done and cite nothing. The
            # old message read "0/N steps still open", which contradicts itself and
            # hides the real gap (no evidence, so nothing can be checked).
            missing.append("the plan is not complete: %d/%d steps are marked done but "
                           "carry no evidence" % (plan["unproven"], plan["steps"]))
        else:
            missing.append("the plan is not complete: it has no evidence-backed done step")
    art_ok, art_missing = _check_artifacts(session_id, ws)
    if art_missing:
        checks.append({"layer": "artefacts", "ok": False, "missing": art_missing[:10]})
        missing.extend(art_missing[:10])
    else:
        checks.append({"layer": "artefacts", "ok": True})
    acc = _check_acceptance(session_id, ws, cfg)
    if acc is not None:
        checks.append({"layer": "acceptance", **{k: v for k, v in acc.items() if k != "output"}})
        if acc.get("ok") is False:
            missing.append("the acceptance check failed (exit %s): %s"
                           % (acc.get("exit_code"), acc.get("command")))
        elif acc.get("ok") is None:
            missing.append("the acceptance check could not run: %s" % acc.get("error"))
    j = None
    if (cfg.get("judge") and plan["complete"] and not art_missing
            and not (acc and acc.get("ok") is not True)):
        j = _check_judge((rec or {}).get("objective"), ws, missing, cfg, session_id)
        if j is None or j.get("ok") is None:
            checks.append({"layer": "judge", "ok": None})
            missing.append("the goal judge returned no usable verdict")
        else:
            checks.append({"layer": "judge", "ok": j.get("ok"),
                           "missing": j.get("missing")})
            if j.get("ok") is False:
                missing.extend([str(m) for m in (j.get("missing") or [])][:10])
    acceptance_passed = bool(acc and acc.get("ok") is True)
    judge_passed = bool(cfg.get("judge") and j and j.get("ok") is True)
    if not acceptance_passed and not judge_passed:
        missing.append("no independent goal verification passed")
    verdict = {
        "verified": not missing,
        "checks": checks,
        "missing": missing,
        "workspace": ws,
        "at": round(time.time(), 3),
    }
    if persist and rec:
        rec["verification"] = verdict
        save(rec)
    return verdict


def continue_after_verification(session_id, max_rounds=10, reason="",
                                failed=False, stopped=False, blocked=False):
    """Reserve one automatic retry, or leave an explicit non-success stop.

    A goal reaches `completed` only in `verify()`'s caller after a positive
    verdict. This counter bounds automatic re-runs without turning a cap into
    success; an exhausted or externally blocked loop is left paused with its gap.
    """
    rec = load(session_id)
    if not rec:
        return {"continue": False, "reason": "no_goal"}
    if rec.get("status") != "active":
        return {"continue": False, "reason": str(rec.get("status") or "inactive")}
    verdict = rec.get("verification") or {}
    if verdict.get("verified"):
        return {"continue": False, "reason": "verified"}
    if stopped:
        rec["status"] = "paused"
        rec["note"] = ("paused by operator Stop; goal remains incomplete: "
                       + "; ".join(verdict.get("missing") or [])[:300])[:400]
        return {"continue": False, "reason": "user_stop", "goal": save(rec)}
    if failed:
        # 2026-12-16 (operator screenshot: goal `paused` + `not verified` with
        # nothing running): a transient provider/tool error parked the goal
        # until a manual resume. It now falls through to the SAME bounded
        # auto-round reservation as any unverified goal — the next turn
        # carries the verifier's gaps (`_resume_message`) — and only the cap
        # parks it, with the error named in the note.
        _fail_missing = [str(x) for x in (verdict.get("missing") or [])
                         if str(x).strip()]
        _fail_detail = "; ".join(_fail_missing[:3]) or str(reason or "goal execution error")
        try:
            _cap = max(1, min(100, int(max_rounds)))
        except (TypeError, ValueError):
            _cap = 10
        try:
            _rounds = max(0, int(rec.get("auto_rounds") or 0))
        except (TypeError, ValueError):
            _rounds = 0
        if _rounds >= _cap:
            rec["status"] = "paused"
            rec["note"] = ("goal loop capped after %d automatic retries "
                           "(execution error): %s" % (_cap, _fail_detail))[:400]
            return {"continue": False, "reason": "error", "goal": save(rec),
                    "missing": _fail_missing}
        _rounds += 1
        rec["status"] = "active"
        rec["auto_rounds"] = _rounds
        _fail_note = _fail_detail
        if reason and str(reason) not in _fail_detail:
            _fail_note = str(reason) + "; " + _fail_detail
        rec["note"] = ("goal execution error; continuing: " + _fail_note)[:400]
        save(rec)
        return {"continue": True, "reason": "execution_error",
                "round": _rounds, "max_rounds": _cap, "missing": _fail_missing}
    missing = [str(x) for x in verdict.get("missing") or [] if str(x).strip()]
    detail = "; ".join(missing[:3]) or str(reason or "goal verification is incomplete")
    checks = {str(x.get("layer") or "") for x in verdict.get("checks") or []
              if isinstance(x, dict)}
    # 2026-12-12 (operator, session `architect`): "no goal-level verifier is
    # configured" was emitted when the judge was SKIPPED, not absent. `verify()`
    # short-circuits the judge when the ARTEFACT layer already found a gap, so the
    # checks carried no `judge` layer and this branch inferred "nothing is
    # configured" — sending the operator to change a configuration that was
    # already right while the real problem was MISSING WORK. A failed artefact
    # layer is missing work by definition: it must fall through to the honest
    # `goal_unverified` stop below. Only when NO layer had a gap AND no
    # acceptance/judge verdict was produced is "no verifier" the true reason.
    _artefact_gap = any(isinstance(x, dict)
                        and str(x.get("layer") or "") == "artefacts"
                        and x.get("ok") is False
                        for x in verdict.get("checks") or [])
    if (progress(session_id).get("complete")
            and "no independent goal verification passed" in missing
            and not ({"acceptance", "judge"} & checks)
            and not _artefact_gap):
        rec["status"] = "paused"
        rec["note"] = ("no goal-level verifier is configured; enable the goal judge "
                       "or configure an acceptance command")[:400]
        # 2026-12-16: httpapi checks `decision.get("ask")` to raise the HITL
        # card, but this arm never returned it — the ask was dead code and the
        # pause was silent. The ASK is the documented intent (9f653de7).
        return {"continue": False, "reason": "no_verifier", "goal": save(rec),
                "missing": missing, "ask": True}
    # 2026-12-13 (operator: "after a goal if not achieved the LLM shall continue
    # if achieved shall stop"): a plan whose OWN list is complete is the agent's
    # CLAIM; the goal is done ONLY when the INDEPENDENT check PASSED. So a
    # complete-but-unverified goal is NOT a stop — it falls through to the SAME
    # auto-round reservation as any other unverified goal and the next turn works
    # the verifier's gaps. The operator ASK stays for the ONE case it was meant for
    # (2026-12-12: "con `_goal_verify` assente … non rischedulare"): NO goal-level
    # verifier is configured at all, handled by the `no_verifier` arm above, where
    # no amount of work can turn the verdict — that one still asks instead of
    # rescheduling. Here the verifier RAN and its gaps are actionable, so we go on.
    if blocked:
        rec["status"] = "paused"
        rec["note"] = ("blocked: " + detail)[:400]
        return {"continue": False, "reason": "blocked", "goal": save(rec)}
    try:
        cap = max(1, min(100, int(max_rounds)))
    except (TypeError, ValueError):
        cap = 10
    try:
        rounds = max(0, int(rec.get("auto_rounds") or 0))
    except (TypeError, ValueError):
        rounds = 0
    if rounds >= cap:
        rec["status"] = "paused"
        rec["note"] = ("goal loop capped after %d automatic retries: %s"
                       % (cap, detail))[:400]
        return {"continue": False, "reason": "max_auto_rounds",
                "goal": save(rec), "missing": missing}
    rounds += 1
    rec["auto_rounds"] = rounds
    rec["note"] = ("goal verification incomplete; continuing: " + detail)[:400]
    save(rec)
    return {"continue": True, "reason": str(reason or "verification_incomplete"),
            "round": rounds, "max_rounds": cap, "missing": missing}


def _effective_status(rec, plan):
    """The TRUTHFUL status: a completed goal whose plan REOPENED is not done.

    Mirrors `verify`: "done" was a claim, and the plan/verification is the
    authority. Never written back here (a read must not mutate) — the caller
    decides; `status()` surfaces it so the bar cannot lie.

    2026-12-12 (operator screenshot: the goal "disappeared" with no verified
    message): an EMPTIED plan (0 nodes) is the ordinary outcome of `todo.write`
    replacing the list after a verified completion — it is not a reopening. A
    completed goal keeps its state; only open work can reopen it.

    2026-12-13 (operator: "if achieved (verified) shall stop … never go out of
    run (doing nothing) when the goal is achieved"): a goal the INDEPENDENT check
    PASSED is DONE. A leftover open todo (the agent's own bookkeeping, or a node it
    opened after the check) must NOT reopen it — reopening kept the session in GOAL
    MODE for ever, so the bar read "active" and every later turn ran a goal whose
    verdict was already final. Only an UNVERIFIED completed goal can reopen.

    2026-12-13 (operator: "goal vanished but 'not verified' still appears in the
    message finale"): the same two states were spelled two ways — the bar hid
    `completed` ALWAYS, while the footer stamped a stale `unverified` from an
    earlier turn. A verified goal's LAST footprint is now non-empty: its
    verification (green, with the check time) is surfaced by `status()` so the
    bar can say so instead of empty.
    """
    st = str((rec or {}).get("status") or "")
    _verified = bool((((rec or {}).get("verification") or {}).get("verified")))
    if (st == "completed" and not _verified
            and not plan.get("complete") and int(plan.get("total") or 0) > 0):
        return "reopened"
    return st


def is_visible(rec):
    """Does this goal still earn a BAR row?

    `completed` hides only when its independent check PASSED — a verified goal is
    finished and the bar must not keep occupying a row for it. A goal that
    completed WITHOUT a pass (`unverified`, `no_verifier`, cap-paused) is not
    done: it stays visible with its verdict, so "no bar" never reads as "done".
    """
    if not rec:
        return False
    if rec.get("status") == "completed":
        return not bool(((rec.get("verification") or {}).get("verified")))
    return True


def settle(session_id):
    """Write the EFFECTIVE status back when it disagrees with the stored one.

    Called on an explicit action (a POST), never on a read: a goal stuck on
    `completed` while its plan has open steps is moved back to `active`, so the
    next pause/resume/continue acts on the real state instead of a stale claim.
    """
    rec = load(session_id)
    if not rec:
        return None
    eff = _effective_status(rec, progress(session_id))
    # "reopened" is a DISPLAY state; the persisted status is one of STATUSES, so a
    # reopened goal is written back as `active` (the real, valid state).
    target = "active" if eff == "reopened" else eff
    if target != str(rec.get("status") or ""):
        rec["status"] = target
        rec.pop("stopped", None)
        rec = save(rec)
    return rec


def _plan_changed_after(session_id, stamp):
    """Was the plan written AFTER `stamp`? (a verdict older than the plan is stale)

    Cheap and model-free: the graph file's mtime. The verdict is stored, so without
    this the panel could show a check that counted `6/19 steps open` against a plan
    that now has 4 open of 26 — numbers that are simply not about the same plan.
    """
    try:
        from longrun.plan import taskgraph
        p = taskgraph.path(session_id)
        return os.path.exists(p) and os.path.getmtime(p) > float(stamp) + 1
    except Exception:  # noqa: BLE001 — staleness is a hint, never a blocker
        return False


def status(session_id):
    """What the Active-goal bar renders: the record plus live plan progress.

    A completed goal whose plan has since REOPENED reports `reopened` (and a
    recorded verification that no longer holds reports `verified: false`), so the
    bar never shows "done" over open steps.

    A verdict OLDER than the plan is marked `stale` and says so: its counts belong to
    the plan of that moment, not to the one on screen (2026-11-02, operator report:
    "the number of steps is misleading"). Only a new `verify()` clears it.
    """
    rec = load(session_id)
    plan = progress(session_id)
    eff = _effective_status(rec, plan)
    ver = (rec or {}).get("verification") if rec else None
    # A stored "verified" is re-judged against the CURRENT plan: reopening work
    # invalidates a previous pass without needing a new model call. An EMPTIED plan
    # (0 nodes) is not a reopening — it is the ordinary aftermath of a completed
    # goal whose todo list was replaced (2026-12-12, operator screenshot), so the
    # verdict must NOT be degraded for it.
    # 2026-12-13: a VERIFIED verdict on a COMPLETED goal is FINAL (operator: "if
    # achieved (verified) shall stop"). The re-judging below applies only while the
    # goal is still being PURSUED — a verified, completed goal that the agent left
    # open todos behind must not be re-flagged as unverified (that is the state that
    # kept the bar reading "active" and the session in goal mode).
    if (ver and ver.get("verified") and eff != "completed" and not plan.get("complete")
            and (int(plan.get("total") or 0) > 0 or int(plan.get("steps") or 0) <= 0)):
        ver = dict(ver, verified=False,
                   missing=(ver.get("missing") or [])
                   + ["the plan reopened: %d/%d steps open" % (plan["open"], plan["steps"])])
    if ver and ver.get("at") and _plan_changed_after(session_id, ver["at"]):
        ver = dict(ver, stale=True,
                   missing=(ver.get("missing") or [])
                   + ["the plan changed after this check — its counts are stale, re-verify"])
    return {"session": session_id, "goal": rec, "progress": plan,
            "effective_status": eff, "verification": ver,
            "visible": is_visible(rec)}
