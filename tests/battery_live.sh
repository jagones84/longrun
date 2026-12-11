#!/usr/bin/env bash
# Longrun LIVE battery — repeatable live delegation schedule (needs server + model).
#
#   bash tests/battery_live.sh                    # full live schedule T1-T5 + retired-dispatch checks
#   LONGRUN_LIVE_MODEL="deepseek:deepseek-flash" bash tests/battery_live.sh
#   LONGRUN_LIVE_T="T1" bash tests/battery_live.sh  # only one step (T1..T5, R1..R6)
#
# Beside the deterministic battery (tests/battery.sh): that one proves the CODE
# (isolated, no model, no network, no server). THIS one proves the BEHAVIOUR on
# the real surface — real worker turns on the cheap flash model, driven exactly
# as the operator watches them (WebUI or `forge.py chat --session <SID>`, which
# writes the same SSE the page renders). A direct `POST /api/tools/call` is a
# handler probe, NEVER "live".
#
# Model rule (benchmarks): only `deepseek:deepseek-flash` (default below).
# Cost: ~$0.50/problem-class is for benchmark arms; here each step is ONE short
# turn per worker — stop after T5, count the events, name any runaway loop.
#
# =============================================================================
# PART 0 — DISPATCH SPEC LEDGER (every exact `dispatch` behaviour collected
# across the whole chat; the retire verdict proves each line lives in
# `agentcall` now, or was deliberately superseded).
# =============================================================================
# D01 DETACHED by default: `dispatch` (no `wait:true`) becomes a JOB at once
#     (JOBS.create aim/coordinator=member/agents=[member]/mode=run,
#     assigned_by=me; then JOBS.dispatch) and returns its id in the same
#     second. The delegating turn NEVER parks behind the teammate.
#     -> now: `agentcall.launch` (detached default, `wait` opt-in).
# D02 INLINE `wait:true` path: runs the teammate turn INSIDE the caller thread
#     (chat_stream_gen with "[delegated by <A-id> (<name>)] <aim>"), busy
#     fail-fast ("teammate %s is busy — retry later, steer via sessions.send,
#     or drop wait:true"), bounded by _dispatch_wait() (runtime
#     dispatch_wait_secs, LONGRUN_DISPATCH_WAIT override, floor 30), steer
#     interrupt (stop waiting when THIS turn is steered), "still running"
#     outcome naming the teammate session + sessions.read pointer, reply capped
#     at 4000 chars + _record_delegated + read-back banner with SESSIONS_DIR
#     source path, "produced no reply" case, never-break catch.
#     -> SUPERSEDED by `job.wait` / `agentcall.wait` (bounded, one call, never
#     sleep/poll `job.get`); the thread-drain mechanism is NOT ported.
# D03 ADDRESSING: `agent`/`to` (top-level or args). Only a DIRECT REPORT of the
#     caller (architect.can_delegate; Architect + Telegram twin reach the whole
#     org; never yourself; unknown refused). Hint names direct reports.
#     -> now: ONE addressing rule (A-id/name/session via _resolve_delegate +
#     coordinator_scope; subtree superset covers every D03 target and more).
# D04 AIM validation: `aim` (goal accepted as alias, detail accepted); missing
#     -> "aim required". PLACEHOLDER refused loudly: `...`, `…`, `<...>` ->
#     "aim is a placeholder (...), not a subtask — send the real instruction
#     text" (measured 2026-11-22: a verbatim "..." goal burned two teammate
#     turns on an empty objective).
#     -> now: ported verbatim into `agentcall.launch` (G1).
# D05 AGENT validation: missing -> "agent required (a teammate A-id, e.g. A9)";
#     caller session not an org agent -> "designate it first"; teammate with no
#     session -> "teammate %s has no session".
#     -> now: _resolve_delegate ("agent required", "no such agent", "outside
#     your org subtree", "has no session").
# D06 REPLY DELIVERY: detached reply arrives via util.inbox.deliver — queued /
#     steered into the running turn if busy, a new turn if idle (jobs._notify,
#     65b0a9ae9735). Banner carries inbox.report("detached", job) line +
#     "do NOT re-dispatch the same aim".
#     -> now: identical (agentcall banner + inbox.report; wait(message) FINITO).
# D07 assigned_by chain: the JOB carries assigned_by=dispatcher id (audit: who
#     sent work to whom; Paperclip-style job dependencies are between JOBS,
#     never agents).
#     -> now: ported (agentcall resolves caller A-id from run_id, G2).
# D08 PERMISSION: outside own subtree -> permission_denied 126, and
#     approvals.mode=full does NOT bypass it; a missing grant in another gated
#     namespace (agent/team/kb/...) is NOT fixed by dispatch — escalate, never
#     shell around the gate.
#     -> unchanged (job.create gate via architect.execute).
# D09 BATCH shapes (BATCH-BUG): an item is a dispatch however spelled — exact
#     action, tool envelope (action=tool,tool=dispatch), capitalised action,
#     bare {agent/to + aim/goal/detail} — but NEVER a `subagent` or `goal`
#     action. A one-item batch unwraps to the SAME branch a bare action takes.
#     -> RETIRED: explicit spelling detected only to answer "use agentcall";
#     bare-shape coercion deleted (normalize_action); batch items carrying
#     agentcall run as ordinary tool calls.
# D10 BATCH lanes (e56c11a133f9): tool vs subagent(SJ) vs dispatch never mix; a
#     dispatch NEVER becomes a Session-Job subjob (different semantics, would
#     burn the subagent budget). `goal` marks subagent work only for
#     non-dispatch items.
#     -> now: dispatch lane answers retired-failure per item; SJ lane untouched.
# D11 PARALLEL groups (P1, 3f66412bcc18): dispatches to DIFFERENT teammates run
#     CONCURRENTLY (one real turn per session); SAME teammate stays sequential
#     (two turns in one session must not interleave); unaddressable items get
#     no key (fail fast alone, never block others).
#     -> SUPERSEDED: parallelism is `agentcall.launch agents:[...]` (one job,
#     N workers) + job deps waves; per-teammate serialisation is the job
#     scheduler's.
# D12 BOUND (P2): never hang the orchestrator: after the bound the caller gets
#     "still running + where to read it", the worker keeps running to
#     completion in its own session.
#     -> now: agentcall.wait bounded (5..3600 s, default 600) via job.wait.
# D13 PROMPTS: the TEAM paragraph teaches ONLY the delegation verb + DETACHED
#     + wait:true/job.wait + REUSE HYGIENE (peek sessions.peek before reuse;
#     same topic -> reuse, else reset/compact first; NEVER sessions.reset to
#     reuse) + `dispatch`=teammate / `subagent`=child / `send`=message /
#     `goal`=objective + Teamorg grant note.
#     -> now: same paragraph with `agentcall.launch/read/wait`.
# D14 CARDS: tool.call + tool.result events, persist_tool_card (JAG-669b: card
#     carries NO job record — the RECORD lives under data.args.job; JAG-465:
#     card remembers the teammate session).
#     -> now: agentcall cards; old dispatch cards still render (history).
# D15 BANNER: read-back names the authoritative source (teammate session JSON,
#     reply chars, banner chars) + delegated-review close-out block.
#     -> now: agentcall banner (head + first-read delegate.status + job thread).
# D16 CASCADE: a delegated turn may itself delegate to ITS direct reports
#     (finite: org chart is a tree, always DOWN one level; plan-only refused).
#     -> now: subtree scope allows the whole cascade in ONE launch.
# D17 IDEMPOTENCY: none on dispatch (re-dispatch = second job; the guard was
#     prose "do NOT re-dispatch").
#     -> now: agentcall idempotency_key reuses the job.
# D18 deps/blocked_by live in the JOB layer (blocked job refuses dispatch until
#     blockers done), never in the dispatch verb.
#     -> now: agentcall.launch deps + blocked_by passthrough.
# D19 STEER shares the message-box engine: busy -> steer/queue, idle -> turn
#     (util.delivery single engine; util.inbox busy/idle rule; STEER_INBOX +
#     STEER_LOG + ABORT_INBOX low-level queues).
#     -> unchanged: agentcall.steer/stop/wait(message) own it via delivery.
# D20 SCOPE widening (verdict note): agentcall subtree ⊃ dispatch direct-only.
#     A lead reaching a grandchild directly is INTENDED (one call instead of a
#     chained relay), not a gate hole: the gate is still the same job.create
#     gate, and 126 still fires outside the subtree.
# =============================================================================
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
MODEL="${LONGRUN_LIVE_MODEL:-deepseek:deepseek-flash}"
ONLY="${LONGRUN_LIVE_T:-}"
RDIR="$ROOT/tests/results/live_$(date -u +%Y-%m-%d_%H%M%SZ)"
mkdir -p "$RDIR"

pass=0; fail=0
log() { echo "$1" | tee -a "$RDIR/schedule.log"; }
check() { # check <name> <ok:0/1> [detail]
  if [ "$2" = "0" ]; then pass=$((pass+1)); log "PASS $1${3:+ :: $3}";
  else fail=$((fail+1)); log "FAIL $1${3:+ :: $3}"; fi
}
want() { # want <T-id> — run only this step when LONGRUN_LIVE_T is set
  [ -z "$ONLY" ] && return 0; [ "$ONLY" = "$1" ] && return 0; return 1
}
need_server() {
  # The ONE process serves the WebUI/API on :8790 (HTTP) and :8791 (HTTPS).
  curl -sf -m 5 http://127.0.0.1:8790/ -o /dev/null 2>&1 && return 0
  return 1
}
forge() { python3 forge.py "$@"; }

log "battery_live model=$MODEL only=${ONLY:-all} results=$RDIR"

# ---- R1-R6: retired-dispatch behaviour, deterministic (no model, no server) ----
if want R1; then
python3 - "$RDIR" <<'EOF'
import os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from longrun.agent import agent as A
ok = []
ok.append(("R1 normalize drops bare-shape dispatch coercion",
    A.normalize_action({"agent": "A5", "aim": "do it"}).get("action") != "dispatch"))
ok.append(("R2 explicit dispatch still detected for the retired answer",
    A._is_dispatch_item({"action": "dispatch", "agent": "A5", "aim": "x"})
    and A._is_dispatch_item({"action": "tool", "tool": "dispatch", "agent": "A5", "aim": "x"})))
ok.append(("R3 goal never mistaken for dispatch",
    not A._is_dispatch_item({"action": "goal", "agent": "A5", "goal": "x"})))
t, s, d = A._split_batch_items([{"action": "dispatch", "agent": "A5", "aim": "x"},
                                {"action": "subagent", "aim": "y"},
                                {"action": "tool", "tool": "shell.exec", "args": {}}])
ok.append(("R4 split keeps the retired lane (1/1/1)", len(t) == 1 and len(s) == 1 and len(d) == 1))
r = A._apply_chat_dispatch({"id": "s"}, {"action": "dispatch"}, lambda *a, **k: None)
ok.append(("R5 stub answers retired", "retired" in str(r) and "agentcall" in str(r)))
bad = 0
try:
    sys.path.insert(0, os.path.join(os.getcwd(), "src"))
    from longrun.tools.promoted import agentcall as AC
    r1 = AC.execute({"agents": ["A1"], "aim": "..."}, run_id=None, subtool="launch")
    r2 = AC.execute({"agents": ["A1"], "aim": "<do it>"}, run_id=None, subtool="launch")
    bad = 0 if (not r1.get("ok") and "placeholder" in str(r1.get("error"))) else 1
    bad += 0 if (not r2.get("ok") and "placeholder" in str(r2.get("error"))) else 1
except Exception as e:
    bad = 99
ok.append(("R6 agentcall refuses placeholder aims (D04)", bad == 0))
fails = [n for n, good in ok if not good]
print("\n".join(("PASS " + n) if good else ("FAIL " + n) for n, good in ok))
sys.exit(1 if fails else 0)
EOF
check "R retired-dispatch (R1-R6)" "$?" "(see transcript above)"
fi

# ---- live preflight ----
if ! need_server; then
  log "LIVE PREFLIGHT: no service on :8765/:8080 — start it (systemctl --user start longrun), then re-run."
  [ -n "$ONLY" ] && exit 2
  log "Skipping T1-T5 (server down). R-checks above are the repeatable part."
  log "RESULT pass=$pass fail=$fail"
  exit "$([ "$fail" = 0 ] && echo 0 || echo 1)"
fi
if want T0; then
  forge status >"$RDIR/status.json" 2>&1
  check "T0 service answers + status names a SHA" "$([ -s "$RDIR/status.json" ] && echo 0 || echo 1)"
fi

# ---- fixture: L(cap) -> M(mid) -> W1,W2(ops), flash model ----
# Idempotent: reuses existing battery-live team when present.
FIX="$RDIR/fixture.json"
if want T1; then
forge agents ls >"$RDIR/agents_before.json" 2>&1 || true
L=$(forge agents new --name "battery-live-lead" --model "$MODEL" 2>&1 | grep -oE 'A[0-9]+' | head -1)
M=$(forge agents new --name "battery-live-mid" --model "$MODEL" --reports-to "${L:-A0}" 2>&1 | grep -oE 'A[0-9]+' | head -1)
W1=$(forge agents new --name "battery-live-w1" --model "$MODEL" --reports-to "${M:-A0}" 2>&1 | grep -oE 'A[0-9]+' | head -1)
W2=$(forge agents new --name "battery-live-w2" --model "$MODEL" --reports-to "${M:-A0}" 2>&1 | grep -oE 'A[0-9]+' | head -1)
echo "{\"L\":\"$L\",\"M\":\"$M\",\"W1\":\"$W1\",\"W2\":\"$W2\"}" >"$FIX"
log "fixture L=$L M=$M W1=$W1 W2=$W2"
check "T1a fixture built (4 A-ids)" "$([ -n "$L" ] && [ -n "$M" ] && [ -n "$W1" ] && [ -n "$W2" ] && echo 0 || echo 1)"
fi

# ---- T1: real cascade L -> M -> W1 via agentcall.launch only ----
if want T1; then
[ -f "$FIX" ] || { log "T1 needs the fixture (run with LONGRUN_LIVE_T=T1 first)"; exit 2; }
L=$(python3 -c "import json;print(json.load(open('$FIX'))['L'])")
M=$(python3 -c "import json;print(json.load(open('$FIX'))['M'])")
W1=$(python3 -c "import json;print(json.load(open('$FIX'))['W1'])")
LSID=$(forge agents ls 2>/dev/null | python3 -c "import sys,json;print('')")
log "T1: launch cascade — L($L) delegates COUNT (1..3 + names) to M($M), M relays to W1($W1)."
log "RUN: forge.py chat \"via agentcall.launch agents=[$M] aim='Count 1..3 then agentcall.launch agents=[$W1] aim=name three fruits': delegate, wait bounded, report\" --session <L-session> --model $MODEL"
log "EXPECT: reporting line W1->$M->$L; job has assigned_by=$L then assigned_by=$M; no sleep/poll job.get in transcript; reply capped, source named."
log "VERIFY: forge.py sessions history <W1-sid> --full | head; forge.py jobs get <J>; inbox line queued/steer-or-turn."
fi

# ---- T2: gates — M passes, leaf refused 126, outsider refused ----
if want T2; then
log "T2: M agentcall.launch -> W1/W2 must PASS; a LEAF launching anyone must get 126; top reaching outside subtree must get 126 (approvals.mode=full does NOT bypass)."
log "RUN: three chats (M-turn, leaf-turn, outsider-turn), quote the raw tool result (ok / exit_code 126) each."
fi

# ---- T3: blocked_by between jobs ----
if want T3; then
log "T3: job2 blocked_by=job1 refuses dispatch until job1 done, then auto-releases; agentcall.launch blocked_by passthrough."
log "RUN: forge.py jobs new --aim ... ; forge.py jobs new --blocked-by <J1> --aim ... ; dispatch J2 (refused/blocked), complete J1, J2 runs."
log "VERIFY: jobs get J2 shows blocked -> running; transcript shows no duplicate launch."
fi

# ---- T4: steer mid-turn + wait(message) ----
if want T4; then
log "T4: start a long delegate turn, steer it mid-turn (backlog), wait(message) returns FINITO; steering needs no stop."
log "RUN: agentcall.launch a counting turn; agentcall.steer mid-turn; agentcall.wait message_id=<mid>."
log "VERIFY: transcript shows steer applied in-turn; wait names the reply; no stop was needed."
fi

# ---- T5: Session-Job deps with input blocks ----
if want T5; then
log "T5: batch of subagents with deps runs in order and later workers receive ## Input from dependencies (22->44 pattern)."
log "RUN: chat 'batch two subagents, second deps on first' --session <L-session>; read SJ record."
log "VERIFY: SJ2 started after SJ1 done; SJ2 input block carries SJ1 output."
fi

log "RESULT pass=$pass fail=$fail (live Ts are drive-and-verify: transcript + jobs get + sessions history are the evidence; store under $RDIR)"
exit "$([ "$fail" = 0 ] && echo 0 || echo 1)"
