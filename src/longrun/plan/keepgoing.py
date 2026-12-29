#!/usr/bin/env python3
"""Completion loop (JAG-129A): the logic that decides whether the harness must
CONTINUE working on a TASK LIST with open steps or stop.

Pattern: Ralph/Stop-hook + Claude `/goal`. The agent does not decide when to
stop: the list decides it, with typed stop conditions
(goal_reached | no_progress | budget | blocked | user_stop).

PURE module: no dependency on server/taskgraph -> testable in isolation.
"""
import hashlib
import json
import time

DEFAULTS = {
    "keepgoing_max": 16,       # continuation rounds before the 'budget' stop
    # 2026-12-12 (operator, SEVERE): goal mode IGNORED `keepgoing_max`, so only the
    # wall clock (max_wall_secs, 2 h) could end a goal turn — one live turn ran 78
    # rounds / 64 steps / 11.8M tokens and closed "incomplete". A goal is still pursued
    # past the ordinary stops, but for at most this MULTIPLE of `keepgoing_max`; the
    # bounded product is the goal round budget.
    "goal_round_mult": 2,
    # 2026-12-12 (operator, screenshot of the turn footer: "⚠ goal not verified · 52
    # rounds · 40 steps · 2.73M tok … you shall not stop with goal not verified").
    # A plan that closes while the INDEPENDENT check did not pass used to END the
    # turn on the spot, even with the round budget barely touched: the operator paid
    # for 52 rounds of work and got a badge instead of another attempt. A complete
    # plan whose goal is not verified therefore keeps working for at most this many
    # rounds, spent on the verifier's own gaps (`_goal_block` injects them every
    # turn). Past it the turn stops as `goal_unverified` — a BOUND, never success.
    "goal_unverified_rounds": 4,
    # 2026-12-18 (session 630119551a60): ONE turn emitted 196 `CALL BLOCKED
    # (repeat #N)` nudges in 47 minutes — the note interpolates the count, so the
    # I-2 identical-injection bound can never suppress one. Past this many refused
    # re-runs of the same FAILED call the turn STOPS instead of nagging further.
    "blocked_repeat_cap": 2,
    # 2026-12-20 (session architect, turn de10abd9): the SUCCESSFUL twin — a
    # verbatim re-run of a call that SUCCEEDED, whose observation comes back
    # byte-identical, past this many repeats stops the turn as
    # `same_call_repeat`. The soft stuck-nudge had no ceiling (31 identical
    # fs.read calls, 30 nudges ignored, operator abort). A changing
    # observation resets the counter, so legitimate polling never trips it.
    "repeat_success_cap": 3,
    # 2026-12-25 (progress gate): the successful-repeat STOP also requires a
    # no-progress turn: fewer than this many DISTINCT new-fact calls since the
    # repeated call's blocked chain began. One re-polled sibling enters the
    # fact set once, so interleaved evasion still stops; a working turn that
    # keeps producing new facts (a coordinator re-checking a listing between
    # real steps) never dies for re-asking. And a refused read-only call
    # earns one probe re-execution per `repeat_probe_progress` new facts.
    "repeat_progress_window": 3,
    "repeat_probe_progress": 3,
    # 2026-12-22 (session 76c7c41238a9, ASKME): the FAILED chain's ceiling —
    # same tool + same error signature, counted across the whole turn; past
    # this many failures the chain is forgiven with a visible warning
    # (2026-12-26: it no longer stops the turn as `failed_repeat`). The verbatim
    # guards (blocked/success caps) key on the call hash; a chain varying
    # its args (29 dummy `job.create` calls, one semantic error) changed
    # its hash every time and was bounded by nothing.
    "failed_repeat_cap": 3,
    # 2026-12-26 (session `architect`, measured live): ONE turn minted 43 jobs
    # with aims like "dummy-placeholder-do-not-create-N" (J111–J185) — every
    # create SUCCEEDED, so no repeat cap (which needs a FAILED signature) ever
    # fired. A single session may hold at most this many NON-TERMINAL jobs open
    # (created/blocked/running, counted from the job store by `assigned_by`).
    # 0 turns the guard off.
    "job_create_open_cap": 12,
    # 2026-12-26 (addendum 3): the per-SESSION creation budget — the GENERAL wall
    # for a session that mints a NEW object every round (create → dispose →
    # create). Every create is a new FACT, so the fact-free guard cannot see the
    # loop, and `job_create_open_cap` stays low because the jobs are not held.
    # Reuses the tool rate machinery under a per-session key; 0 cap turns it off.
    "job_create_session_cap": 30,
    "job_create_session_window_secs": 86400,
    # J16.1: retries of a failed model/provider call before the turn closes with
    # the classified control cause. A provider failure never ends the run abruptly.
    "model_error_retries": 2,
    "no_progress_rounds": 2,  # rounds without progress before the 'no_progress' stop
    # 2026-12-29 (operator): bounded auto-continue recoveries for a no_progress
    # stop while steps remain OPEN — the caller resets stale/fact counters and
    # injects a recovery nudge; only past this many recoveries does the turn
    # truly stop (and then the verifier still judges it). 0 = old hard stop.
    "no_progress_recoveries": 3,
    # 2026-12-26 (operator, session 9524401f0c6b + architect): the per-turn
    # FACT-FREE cap. The repeat contract forgives every repeated call, and
    # the keepgoing `stale` measure reset on ANY executed tool (`worked`),
    # so a turn re-reading identical bytes amid rotating harness injections
    # (observation / nudge / closure-check / system) produced zero new
    # facts yet never scored a single stale round. Progress is NEW FACTS
    # (a call whose observation differs from that call's previous one —
    # the `_progress_hashes` set), never activity: this many consecutive
    # iterations with dispatched calls but no new fact stop the turn as
    # `no_progress`, whatever the harness injected between them. The cap
    # sits ABOVE the longest legitimate fact-free rhythm the suite locks
    # (741a6dd00165 §C: six receipt-answered re-issues of one write before
    # the answer — verification and receipt rhythms are fact-free BY
    # DESIGN) and far below any spin worth the name.
    "fact_free_rounds": 8,
    "max_wall_secs": 7200,    # time cap per run
    "subagent_max_depth": 3,  # maximum depth of the nesting
    # JAG-171: when True the harness insists on its own (up to keepgoing_max) before
    # stopping; when False, at the first stop attempt with open steps it hands
    # control to the human right away (HUMAN IN THE LOOP).
    "autocontinue": True,
    # I-1 (2026-11-04): how many unexecutable replies in a row the harness retries
    # before it SWITCHES STRATEGY (self-check, then plain prose) instead of ending
    # the turn. It used to be the hardcoded `agent.INVALID_REPLY_CAP`, so the
    # recovery measured on 2026-11-02 (session 777378644e9c) was not tunable.
    # `agent.invalid_reply_cap()` reads it; the constant stays as the fallback.
    "invalid_reply_cap": 4,
    # I-2 (2026-11-04): how many times the SAME (kind, text) injection may reach
    # the model in ONE turn. A byte-identical repeat carries no new information —
    # the model already has those exact bytes — so this is the one form of a
    # context budget that cannot lose anything the harness wanted to say. `1` =
    # the first copy only; `0` or negative DISABLES the bound (the knob has no
    # floor: unlike `invalid_reply_cap` it is not a safety valve). A tool
    # `observation` is never suppressed — its payload is data the model must see.
    "inject_identical_cap": 1,
}


def cfg(override=None):
    """Runtime config: DEFAULTS <- config/tools.yaml (runtime) -> explicit override."""
    from longrun.tools.registry import section_config
    return section_config("runtime", DEFAULTS, override)


def hitl_gate(reason, open_nodes, autonomous=False):
    """Whether the HUMAN IN THE LOOP gate must fire (JAG-295).

    It fires only when there ARE open steps, the stop is a real one (not a user
    pivot) AND a human is present. A headless turn — a JOB or a routine runs with
    `autonomous=True`, no browser attached — has NOBODY to answer, so it must
    never gate: the turn just stops and the open steps stay in the graph.
    """
    # JAG-462: an ABORTED turn (`reason == "user_stop"`) must NEVER gate. The whole
    # keepgoing decision already returns `user_stop` when the operator pressed Stop,
    # and the tail gate in the chat loop excludes aborted turns — but this gate did
    # not, so pressing Stop immediately popped a "⏸ Paused — N open step(s)" card.
    return (bool(open_nodes) and reason not in ("user_pivot", "user_stop")
            and not autonomous)


def state_hash(nodes):
    """Stable hash of the nodes' state (id,status): detects 'no progress'."""
    items = sorted("%s:%s" % (n.get("id"), n.get("status")) for n in (nodes or []))
    return hashlib.sha256(("|".join(items)).encode("utf-8")).hexdigest()


def tool_hash(tool, args):
    """Hash of a tool+args call: detects identical repetition."""
    try:
        blob = json.dumps({"t": tool, "a": args}, sort_keys=True, default=str)
    except Exception:  # noqa: BLE001
        blob = "%s:%s" % (tool, args)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def decide(open_nodes, rounds, stale, started, now=None, aborted=False, blocked=False,
           steer=False, override=None, goal_mode=False, goal_complete=None,
           goal_verified=None, goal_unverified_rounds=0, goal_steps=None,
           empty_reply=False, no_progress_recoveries_used=0):
    """Decide whether to continue. Returns {"continue": bool, "reason": str|None}.

    Priority order (the first one that triggers wins): user_stop, goal_reached (verified) / goal_unverified,
    blocked, budget (time), goal_budget (rounds, goal mode), budget (rounds), no_progress.
    `steer` forces continuation (user redirection) even with an empty list. Explicit
    `/goal` runs ignore the ORDINARY round and no-progress stops while work remains,
    but they are NOT unbounded: the goal survives `keepgoing_max × goal_round_mult`
    rounds (then it stops as `goal_budget`) and at most 2 × no_progress_rounds
    consecutive stale rounds (then `no_progress`); a blocker, cancellation, an
    evidence-backed completion, or the wall-clock safety cap also ends them. A Matrix
    policy hook may add its own stop, but cannot label an incomplete goal as reached.
    In goal mode a complete plan whose goal the INDEPENDENT check did not verify stops
    as goal_unverified — never goal_reached (2026-12-12).

    Queue vs steer under an ACTIVE goal (asked 2026-11-02; the arbitration is
    DELIBERATE, not incidental — Kiro CLI, OpenClaw and Codex arbitrate the same
    way): a STEER belongs to the turn that is already running and lands inside it
    (`agent.drain_steer`), so here `steer=True` beats a budget / no-progress stop
    but never an evidence-backed `goal_complete`. A QUEUED message instead opens a
    NEW turn when the current one ends; because a durable ACTIVE goal owns every
    turn of its session (`httpapi._goal_mode_of`), that new turn is ALSO a goal
    turn and does not replace the objective (`httpapi._goal_begin` only replaces it
    for an explicit `/goal`). To re-aim a running goal, steer it, do not queue it.
    """
    c = cfg(override)
    if goal_unverified_rounds is None:
        # ONE home for the bound: config/tools.yaml `runtime.goal_unverified_rounds`,
        # mirrored in DEFAULTS. No numeric literal at the call site.
        goal_unverified_rounds = c.get("goal_unverified_rounds", 4)
    now = time.time() if now is None else float(now)
    if aborted:
        return {"continue": False, "reason": "user_stop"}
    # 2026-12-28: an empty-reply fallback is a model/transport failure, never
    # success — it must not close as done/goal_reached even on a complete plan.
    if empty_reply:
        return {"continue": False, "reason": "empty_reply"}
    # A verified verdict with steps==0 (stale verdict, emptied/reset plan) is
    # not evidence anything was done: never goal_reached.
    if goal_steps is not None:
        try:
            if int(goal_steps) <= 0:
                goal_verified = False
        except (TypeError, ValueError):
            goal_verified = False
    if open_nodes <= 0:
        if goal_mode:
            if goal_complete:
                # 2026-12-12 (operator): "goal reached" is the TASK LIST's verdict, not
                # the GOAL's. With a durable goal the record's INDEPENDENT verdict is the
                # authority, so a complete list whose goal is not verified stops as
                # `goal_unverified` — never `goal_reached`, which the turn footer would
                # then print over a "not verified" badge (the operator's live contradiction).
                if goal_verified:
                    return {"continue": False, "reason": "goal_reached"}
                # 2026-12-12 (operator, turn-footer screenshot: "⚠ goal not verified ·
                # 52 rounds · 40 steps · 2.73M tok … you shall not stop with goal not
                # verified … BY DESIGN"). A complete plan whose goal did not verify is
                # NOT the end of the TURN: it keeps working for a BOUNDED number of
                # rounds on the verifier's own gaps, which `_goal_block` injects into
                # every prompt. Stopping on the spot burned a 52-round turn and handed
                # back a badge. The bound is per-TURN; 2026-12-13 (operator: "after a
                # goal if not achieved the LLM shall continue") the goal KEEPS being
                # pursued ACROSS turns — `goal.continue_after_verification` now
                # continues a complete-but-unverified goal instead of pausing to ask,
                # so a bounded turn is a checkpoint, never the end of the pursuit.
                # `goal_unverified_rounds <= 0` keeps the old hard stop for a caller
                # that opts out.
                if int(rounds) < max(0, int(goal_unverified_rounds)):
                    return {"continue": True, "reason": "goal_unverified_retry"}
                return {"continue": False, "reason": "goal_unverified"}
            if steer:
                return {"continue": True, "reason": None}
            if now - float(started) >= float(c["max_wall_secs"]):
                return {"continue": False, "reason": "budget"}
            return {"continue": True, "reason": "goal_recovery"}
        if steer:
            return {"continue": True, "reason": None}
        return {"continue": False, "reason": "goal_reached"}
    if blocked:
        return {"continue": False, "reason": "blocked"}
    # JAG-463: a HUMAN STEER must never be dropped by a budget / no-progress stop.
    # The operator typed a directive while the turn was running; the round/time cap
    # used to win, the loop stopped, and the steer was never drained — the live
    # "forced steer doesn't cause the LLM to proceed".
    if steer:
        return {"continue": True, "reason": None}
    if now - float(started) >= float(c["max_wall_secs"]):
        out = {"continue": False, "reason": "budget"}
    elif goal_mode:
        # 2026-11-02: a goal is pursued past the ordinary round/no-progress stops, but
        # NOT forever. Measured on a live goal turn: the model repeated the same
        # `self.tools` call for minutes while the only bound was the 1 h wall clock.
        # TWO recovery attempts (2 × no_progress_rounds of consecutive stale rounds) end
        # the turn as `no_progress` — a NO-PROGRESS bound, NOT the round budget (the round
        # budget is the `goal_budget` arm below). Either way the goal stays ACTIVE, the
        # independent verdict records what is missing, and the operator resumes with a
        # nudge instead of paying for a spin.
        if int(stale) >= int(c["no_progress_rounds"]) * 2:
            # 2026-12-29 (operator, remote etiology): the goal arm hard-stopped
            # here with no recovery — the same silent-close class as the
            # ordinary arm. Bounded recoveries first (caller resets stale);
            # past the bound the honest stop stands and the goal stays ACTIVE.
            if int(no_progress_recoveries_used or 0) < int(c.get("no_progress_recoveries", 0) or 0):
                out = {"continue": True, "reason": "no_progress_recovery"}
            else:
                out = {"continue": False, "reason": "no_progress"}
        elif int(stale) >= int(c["no_progress_rounds"]):
            out = {"continue": True, "reason": "goal_recovery"}
        elif int(rounds) >= int(c["keepgoing_max"]) * int(c.get("goal_round_mult", 2)):
            # 2026-12-12 (operator, SEVERE): the goal arm IGNORED the round cap, so only
            # the wall clock (max_wall_secs, 2 h) could end a goal turn — one live turn ran
            # 78 rounds / 64 steps / 11.8M tokens and closed "incomplete". A goal is still
            # pursued past the ordinary stops, but a bounded multiple is the budget: the
            # turn stops with a TYPED reason, the goal stays ACTIVE and the independent
            # verdict records what is missing, so the operator resumes with a nudge.
            out = {"continue": False, "reason": "goal_budget"}
        else:
            out = {"continue": True, "reason": None}
    elif int(rounds) >= int(c["keepgoing_max"]):
        out = {"continue": False, "reason": "budget"}
    elif int(stale) >= int(c["no_progress_rounds"]):
        # 2026-12-29 (operator: "I don't want to see anymore agents blocked by
        # no progress ... make continue automatically, not close the session
        # until no remaining exist"): with steps OPEN a stale round earns a
        # bounded RECOVERY (caller resets stale/fact counters + nudges a
        # strategy change) instead of closing the turn. Past the bound the
        # stop is honest no_progress and the verifier judges it.
        if int(open_nodes) > 0 and int(no_progress_recoveries_used or 0) < int(c.get("no_progress_recoveries", 0) or 0):
            out = {"continue": True, "reason": "no_progress_recovery"}
        else:
            out = {"continue": False, "reason": "no_progress"}
    else:
        out = {"continue": True, "reason": None}
    try:
        from longrun.core import matrix as _mtx
        adj = _mtx.call_hook("plan", "decide_keepgoing", out, open_nodes, rounds, default=out)
        if isinstance(adj, dict) and "continue" in adj:
            if (goal_mode and not goal_complete and not adj["continue"]
                    and adj.get("reason") == "goal_reached"):
                return {"continue": True, "reason": "goal_recovery"}
            return adj
    except Exception:  # noqa: BLE001
        pass
    return out
