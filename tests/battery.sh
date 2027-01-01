#!/usr/bin/env bash
# Longrun regression battery — Auto-discovered, deterministic, ISOLATED tests.
#
#   bash tests/battery.sh          # fast gate: heavy tests skipped, tests run in PARALLEL
#   LONGRUN_BATTERY_FULL=1 bash tests/battery.sh   # full suite (adds the heavy tests)
#   LONGRUN_BATTERY_JOBS=1 bash tests/battery.sh   # force sequential (debugging)
#   LONGRUN_BATTERY_TESTS="c686a8cdf7b6_stop_kills_work" bash tests/battery.sh  # only these (+ UI guard)
#   LONGRUN_BATTERY_UI=0 bash tests/battery.sh     # drop the UI guard from a targeted run
#   LONGRUN_BATTERY_WAIT=1 bash tests/battery.sh   # queue for the host lock instead of failing fast
#   bash tests/battery.sh --status                 # THE FLAG: is a battery running? check BEFORE launching
#   LONGRUN_BATTERY_WORKERS=0 bash tests/battery.sh # skip the serialised worker-boot phase
#   LONGRUN_BATTERY_DRYRUN=1 bash tests/battery.sh  # print the plan (jobs/priority/tests), run nothing
#   bash tests/battery_tmp.sh      # the targeted launcher (overwritten per fix)
#
# JAG-449: the heavy tests (real vector-index builds / doc ingestion) are ~50s
# together and are SKIPPED by default so the gate stays quick. Every test gets its
# OWN throwaway LONGRUN_* dirs, so the suite is safe to run in parallel; only the
# .pyc cache is shared (python writes it atomically).
#
# HOST PROTECTION (2026-12-27 incident: a 12-way sweep on nproc=20 pinned all cores,
# filled swap and OOM'd the GPU graphics context — NVRM NV_ERR_NO_MEMORY — while the
# X11/GNOME desktop shared the same cores). Four guards, in this file:
#   1. one battery per HOST (flock on a host-scoped lock file, derived not hard-coded);
#   2. a default job count with desktop headroom (nproc/3, floor 2, cap 12);
#   3. the real whisper/XTTS worker-boot tests in their OWN class, run in a dedicated
#      SINGLE-WORKER phase, never in the parallel sweep (WORKER_TESTS below);
#   4. the whole process tree re-execs under nice/ionice so the desktop wins.
# The run also records peak load / memory pressure beside the summary.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# Absolute path to THIS script, captured BEFORE the cd: the priority re-exec below
# re-invokes it, and a relative "$0" would no longer resolve from $ROOT.
SELF="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
cd "$ROOT" || exit 1
# Exported so the xargs subshells (parallel `_run_one`) see it: `_isolated_py`
# builds the tripwire PYTHONPATH from `$ROOT`.
export ROOT

# ---------------------------------------------------------------- priority ----
# The X11/GNOME desktop shares these cores AND this memory, so the gate must LOSE
# every race for the CPU. Re-exec this process (and thus every child it spawns: the
# xargs sweep, the worker-boot phase) under nice/ionice. The `LONGRUN_BATTERY_NICED`
# guard makes the re-exec happen exactly once.
if [ "${LONGRUN_BATTERY_NICED:-0}" != "1" ]; then
  _NICE="${LONGRUN_BATTERY_NICE:-10}"
  _IONICE=""
  command -v ionice >/dev/null 2>&1 && _IONICE="ionice -c2 -n7"
  # shellcheck disable=SC2086  # $_IONICE is a deliberate two-word command
  LONGRUN_BATTERY_NICED=1 exec nice -n "$_NICE" $_IONICE bash "$SELF" "$@"
fi

# TREE-BOUND REUSE (2027-01-01, agent-churn diagnosis): a completed run
# that measured THIS exact tree with THIS exact selection is replayed,
# not re-run. Provenance alone did not stop the waste (31 launches ->
# 6 summaries on 2027-01-01; reds from moved trees cost archaeology).
# The selection key covers every env flag that changes what runs; it
# is stamped into the summary as sel= and legacy runs (no sel) never
# reuse. Dirty trees, moved trees, LONGRUN_BATTERY_NO_REUSE=1 and
# DRYRUN always run fresh. Decision: tests/battery_reuse.py (pin
# e79f10bd7a49). The fast path below replays WITHOUT contending for
# the host lock; _battery_reuse_try is re-invoked after the lock.
SEL_SRC="full=${LONGRUN_BATTERY_FULL:-0}|tests=${LONGRUN_BATTERY_TESTS:-all}|ui=${LONGRUN_BATTERY_UI:-1}|workers=${LONGRUN_BATTERY_WORKERS:-1}"
SEL_KEY="$(printf '%s' "$SEL_SRC" | md5sum | cut -d' ' -f1)"
_battery_reuse_try() {
  [ "${LONGRUN_BATTERY_NO_REUSE:-0}" = "1" ] && return 1
  [ "${LONGRUN_BATTERY_DRYRUN:-0}" = "1" ] && return 1
  local _line _dir _fail _summary _pass _total _crash
  _line="$(python3 "$ROOT/tests/battery_reuse.py" "$ROOT/tests/results" "$1" "$2" 2>/dev/null || true)"
  [ -n "$_line" ] || return 1
  _dir="${_line%%$'\t'*}"
  _fail="${_line##*$'\t'}"
  _summary="$(head -1 "$_dir/summary.txt" 2>/dev/null)"
  _pass="$(printf '%s' "$_summary" | sed -n 's/.* pass=\([0-9]*\).*/\1/p')"
  _total="$(printf '%s' "$_summary" | sed -n 's/.* total=\([0-9]*\).*/\1/p')"
  _crash="$(printf '%s' "$_summary" | sed -n 's/.* crashes=\([0-9]*\).*/\1/p')"
  if [ -n "${RDIR:-}" ] && [ -d "$RDIR" ]; then rmdir "$RDIR/failures" "$RDIR" 2>/dev/null || true; fi
  echo "=== battery: REUSED completed run $_dir — tree $1 unchanged, selection identical (LONGRUN_BATTERY_NO_REUSE=1 forces a fresh run) ==="
  if [ "${_fail:-0}" -eq 0 ]; then
    echo "=== battery: $_pass/$_total GREEN ==="
  else
    echo "=== battery: $_pass/$_total FAIL=$_fail$([ "${_crash:-0}" -gt 0 ] && echo " · $_crash CRASHED") ==="
    ls "$_dir/failures" 2>/dev/null | sed 's/\.log$//' | head -20 | sed 's/^/  FAIL: /'
  fi
  echo "$_summary"
  echo "results dir:  $_dir (reused)"
  exit "$_fail"
}
EARLY_TREE="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
[ -n "$(git status --porcelain 2>/dev/null | head -1)" ] && EARLY_TREE="$EARLY_TREE+dirty"
_battery_reuse_try "$EARLY_TREE" "$SEL_KEY" || true

# ------------------------------------------------------------- host lock ------
# At most ONE battery per HOST, across every worktree and every caller (CLI,
# tools/promoted/test.py, an agent). flock is held open on fd 9 for the life of the
# run; the kernel drops it when the process dies, so a crashed holder leaves NO
# stale lock to reap by hand. Fail-fast by default: the message NAMES the holder
# instead of a silent wait. LONGRUN_BATTERY_WAIT=1 queues instead (bounded by
# LONGRUN_BATTERY_WAIT_SECS, default 900). Exit code 3 = lock held elsewhere.
# ONE lock home for every caller (2027-01-01 incident: deriving the home from
# XDG_RUNTIME_DIR split the lock in two — desktop/service shells locked under
# /run/user/<uid>, plain ssh/agent shells under ~/.longrun, and two batteries
# ran "independently" on one host, each holding its own lock. One entity, one
# home: ~/.longrun, overridable only explicitly via LONGRUN_BATTERY_LOCK_DIR).
LOCK_BASE="${LONGRUN_BATTERY_LOCK_DIR:-$HOME/.longrun}"
mkdir -p "$LOCK_BASE" 2>/dev/null || true
LOCK_FILE="$LOCK_BASE/longrun-battery.lock"
HOLDER_FILE="$LOCK_BASE/longrun-battery.holder"
# THE FLAG (operator order, 2027-01-01): `battery.sh --status` answers "is a
# battery running?" BEFORE anyone launches — holder pid/root/started/selection
# when one is, a plain "not running" when none is. No side effects: it never
# touches the lock. Exit 0 = running, 1 = not running (a holder whose pid is
# dead is stale and reported as not running).
if [ "${1:-}" = "--status" ]; then
  if [ -f "$HOLDER_FILE" ]; then
    _h="$(cat "$HOLDER_FILE" 2>/dev/null || true)"
    _pid="$(printf '%s' "$_h" | sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p')"
    if [ -n "$_pid" ] && kill -0 "$_pid" 2>/dev/null; then
      echo "BATTERY RUNNING: $_h"
      exit 0
    fi
    echo "BATTERY NOT RUNNING (stale holder, pid dead): $_h"
    exit 1
  fi
  echo "BATTERY NOT RUNNING"
  exit 1
fi
if ! : >"$LOCK_FILE" 2>/dev/null; then
  echo "=== battery: host lock not writable ($LOCK_FILE) — continuing with NO host lock ===" >&2
else
  exec 9>"$LOCK_FILE"
  if [ "${LONGRUN_BATTERY_WAIT:-0}" = "1" ]; then
    if ! flock -w "${LONGRUN_BATTERY_WAIT_SECS:-900}" 9; then
      echo "=== battery: gave up waiting for the host lock ($LOCK_FILE) ==="
      exit 3
    fi
  elif ! flock -n 9; then
    _holder="$(cat "$HOLDER_FILE" 2>/dev/null || echo unknown)"
    echo "=== battery: another battery already holds the host lock ($LOCK_FILE) ==="
    echo "    holder: $_holder"
    echo "    Wait for it to finish, or set LONGRUN_BATTERY_WAIT=1 to queue."
    exit 3
  fi
  printf 'pid=%s root=%s started=%s selection=%s\n' "$$" "$ROOT" "$(date -u +%FT%TZ)" "${LONGRUN_BATTERY_TESTS:-ALL}${LONGRUN_BATTERY_FULL:+ FULL}" > "$HOLDER_FILE" 2>/dev/null || true
  trap '[ -n "${HOLDER_FILE:-}" ] && rm -f "$HOLDER_FILE" 2>/dev/null' EXIT
fi

# Per-run RESULTS dir (2026-12-06): a DATED folder under `tests/` (where the tests
# live), gitignored and recreated on EVERY run. The run's summary, progress log and
# failing-test logs are copied there, so the results sit beside the tests instead of
# only in `.agent/logs/` or the throwaway `$TMP`. `tests/results/` is gitignored.
RUN_TS="$(date -u +%Y-%m-%d_%H%M%SZ)"
RDIR="$ROOT/tests/results/$RUN_TS"
mkdir -p "$RDIR/failures"
# Live-file snapshot guard (autodebug 20261219-1355): a test must never rewrite
# the operator's live routing.local.yaml or delete Global_rules.md. Hash both
# at start; a change at end fails the run and names the file.
_live_hash() { [ -f "$1" ] && md5sum "$1" | cut -d' ' -f1 || echo ABSENT; }
LIVE_ROUTING="$ROOT/config/routing.local.yaml"
LIVE_GR="$HOME/.longrun/config/Global_rules.md"
LIVE_ROUTING_BEFORE="$(_live_hash "$LIVE_ROUTING")"
LIVE_GR_BEFORE="$(_live_hash "$LIVE_GR")"

# TREE PROVENANCE (2027-01-01, pin-design mandate): a red is adjudicable only
# against the tree that produced it, and this checkout MOVES while the gate
# runs (~41 merges/day land on trunk). Record HEAD + dirtiness at START; the
# summary also records the END sha when it moved, so a red that was stale at
# birth is recognisable at a glance instead of costing an archaeology dig.
TREE_SHA="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
if [ -n "$(git status --porcelain 2>/dev/null | head -1)" ]; then
  TREE_SHA="$TREE_SHA+dirty"
fi

# TREE-BOUND REUSE (2027-01-01, agent-churn diagnosis): the gate proper.
# A completed run that measured THIS exact tree with THIS exact
# selection is replayed, not re-run (the fast path before the host
# lock is above; this re-check covers the queued case, where the run
# ahead of us in the lock may have just produced the result).
# Decision: tests/battery_reuse.py, pin e79f10bd7a49.
_battery_reuse_try "$TREE_SHA" "$SEL_KEY" || true


TMP="$(mktemp -d "${TMPDIR:-/tmp}/sf-battery-XXXXXX")"
PYC="$TMP/pyc"
RES="$TMP/results"
export PYTHONPYCACHEPREFIX="$PYC"
# EV-45b: never READ or WRITE a bytecode cache next to the source. Measured
# 2026-10-30: a `__pycache__/jobbench_compare.cpython-312.pyc` written by a manual
# driver run made a test assert on the OLD function body (a pin failed while the
# source carried the fix). On this network mount the source mtime can land in the
# same coarse tick as a previous compile, so python considered the stale .pyc
# valid. Deterministic gate = no bytecode cache at all.
#
# c686a8cdf7b6: "no cache at all" also meant every one of the 442 test processes recompiled
# the whole package — measured 0.65 s of a 0.70 s import (.agent/trash/import_probe.py:
# 0.655/0.663/0.679/0.801/0.617 s cold vs 0.043 s from cache). The cache now lives in
# THIS run's throwaway dir and is precompiled ONCE below, so it can never be stale
# across runs (the dir is new every run) and the tests stay read-only
# (PYTHONDONTWRITEBYTECODE=1): no test can ever write a .pyc, and nothing is written
# next to the source. LONGRUN_BATTERY_NOPYC=1 restores the compile-every-time path.
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$PYC" "$RES"
if [ "${LONGRUN_BATTERY_NOPYC:-0}" != "1" ]; then
  python3 -m compileall -q -j 0 src >/dev/null 2>&1 || true
fi

# Live progress log. The aggregate summary only prints when EVERY test is done, so a
# hung gate used to look like an empty screen. This file is TRUNCATED on every run
# and appended by each test as it starts/finishes: the last START without its END
# names the test that is stuck.
PROGRESS="$ROOT/.agent/logs/battery-progress.log"
mkdir -p "$(dirname "$PROGRESS")"
: > "$PROGRESS"
export PROGRESS

# Heavy tests skipped unless LONGRUN_BATTERY_FULL=1
SLOW_TESTS="d5937b85b7b3_doc_ingest ac4700d1112f_codebase_index 03e8275521af_pdf_kb 77602c507182_knowledge_notebooks 1e14f39ffe7e_embed_providers 66f62d1807d3_research"

# LOCAL MODELS ARE FORBIDDEN IN THIS BATTERY (operator, 2026-12-08).
#
# A test must never load, wake or talk to a LOCAL model. On this machine a local
# model is a 57 GB Strata/Qwen pack behind `llm-router` (127.0.0.1:8180) read from
# `config/providers.local.yaml`: touching it loads tens of GB of weights, spins the
# GPU and makes the whole box sluggish — and a parallel sweep did exactly that
# (dozens of /v1/chat/completions, 429s, 57.7 GB resident) while the operator saw
# the GPU "working" with no chat running.
#
# Two layers enforce it:
#   1. EVERY test runs with LONGRUN_OFFLINE=1 (see `_isolated_py`), and
#      `longrun.model.providers` honours it in `reachable()`, `probe()` and
#      `probe_model()` — an offline process opens NO socket and can NEVER make a
#      chat completion, so a local model cannot be woken by construction.
#   2. If a test genuinely NEEDS a real local model it is listed HERE and never
#      run by the battery, full or targeted. Such work is a ONE-OFF done by hand
#      in a scratch shell (LONGRUN_BATTERY_LOCAL=1 to override for that run), and
#      then stopped — never part of the recurring gate.
LOCAL_MODEL_TESTS=""

# A local-model test is not "slow": it is out of scope for the gate. Kept as an
# explicit list so the rule is auditable; add a stem here, not a silent skip.

# HOST-HEAVY WORKER TESTS (2026-12-27 incident). These boot the REAL speech stack —
# `longrun.util.stt_worker` (whisper) and `longrun.util.tts_worker` (coqui XTTS) —
# which load multi-hundred-MB / GB models. Inside a 12-way sweep their loads ran on
# CPU and pinned all 20 cores (measured: 98% util, swap full, /proc/pressure/memory
# full, NVRM NV_ERR_NO_MEMORY OOM'ing the GPU graphics context). They are therefore
# REMOVED from the parallel sweep and run in a dedicated SINGLE-WORKER phase below:
# same files, same assertions, serialised — never skipped (LONGRUN_BATTERY_WORKERS=0
# opts out for a deliberate one-off run). Add a stem here, not a silent skip.
WORKER_TESTS="c29df57eb4d4_stt_worker_env 5fed7baae438_stt_idle_exit 330a143e0ca8_voice_finds_what_is_installed 3bd1def3e794_voice_upload_auth b73e24d88657_stt_language 4bace32f5c24_voice_stt_tts_status_has_one_source_of_truth"
HOST_WORKERS="${LONGRUN_BATTERY_WORKERS:-1}"

# NON-TEST modules living beside the tests (2026-12-07): the battery discovers
# acceptance modules BY CONTENT (`tests/acceptance/*.py`), not by a `v*` prefix,
# because a test ID is now a content-derived hash (`scripts/new_test.py`) instead
# of a sequential number two agents can steal from each other. Measured that day:
# two sessions minutes apart both allocated `30050f9555b8` in different worktrees, and a
# sequential number CANNOT be made safe by discipline — it is allocated by reading
# a directory the other writer has not written yet. A module in this folder that is
# NOT a test (a shared fixture, a helper) is named HERE and never run as one;
# adding a fixture means adding its stem.
NON_TESTS="perf_multiagent_fixture conftest _prompt_source"

# UI GUARD (2026-11-09): commit `23d4528` brought real deck work in `orbit.html` but wrote
# `webui/index.html` from a base OLDER than the approved UI, so the pane toggles, the
# remembered panes, Ctrl/Cmd+B, the phone rail density and the drawer-closing jump vanished
# while the in-flight gate carried only that stream's tests (restored in `c07f212`). A
# TARGETED run therefore always adds these shell/rail/pane pins: a file replaced by an
# older copy fails on the spot. `LONGRUN_BATTERY_UI=0` opts out for a deliberate rewrite.
UI_GUARD="447f3313e17f_appearance_theme e2c520a163a9_shell_fixes 967cf40eaef4_panel_resize d7fef3f8771a_inspector_bulk_toggle
7af7bb90f2a8_agents_session_button 4ba7e14e7c7f_view_cols_fit 52bdeae425c4_rail_grammar
6ec72e55a3bb_mobile_drawers b0844a242519_ui_icons d40ea115eddd_invalid_reply_recovery 4e5055978edd_landscape_chat
dca620f4337b_session_ids_and_sparkle_cache 7ae0eea9ae0f_ui_a11y_gate 5fe07bb7a727_team_click_and_page_fit
64dc10710223_rail_groups_team_colour_and_compact_rows b393ef4ac309_deck_fit_and_row_menus 8b6ff15dc187_no_team_bulk
6d6bc9f67132_composer_session_drafts e50c80813b7f_queued_message_visible 0475bf046b99_file_cards_heads_drag_slash
dee6aa7d941e_team_scope_one_group ccd8dfb9da2f_transcript_log_and_thought_frame
8d3d3439d4cc_transcript_rhythm_harness_and_diff 566e66700cbc_title_and_context_ring
da4eee36aa04_typography_superbar_and_links 7d4be285a5fa_context_ring_spark_bar_rows 6b458bf1d74e_dropup_header_and_filter_sheet
6177bc31fd20_compact_strip_hover_id_and_name 311d48ad7481_rail_density_and_themed_select
214faa7e9bdb_context_card_and_filter_menu cf135d8c706e_clean_stream_and_rules_folder
b5112a01d438_composer_status_strip e4084fdfa941_market_detail_and_origin
3960d1e26b0e_queue_delivery_and_badge ef5c5dd4d36f_resume_starts_a_goal_turn
2cbc537223de_rail_head_mask_and_density
593e79beaaa5_assign_menu_touch
0c32eebf40df_assign_select_search 5c34eb12747e_mobile_bottombar_fullwidth b8c917a6eb93_ui_icon_and_status_bars 45ebf3118b65_orbit_selection_gather b3c937afcd78_panel_tabs_and_agent_menu
d4e47fcad01a_webui_script_balance 3203876b9031_webui_inline_js_parses"

# TARGETED run (the fix under test): `LONGRUN_BATTERY_TESTS="<id>_<slug> ..."` runs
# ONLY those files (plus the UI guard below); each name is a content-hash test id as
# `scripts/new_test.py` mints it. The launcher is tests/battery_tmp.sh, overwritten on
# every fix. A name that does not exist is an ERROR (exit 2): an empty battery would
# print GREEN and prove nothing.
ONLY="${LONGRUN_BATTERY_TESTS:-}"
LIST=""
WORKER_LIST=""
SKIP=0
LM_SKIP=0
W_SKIP=0
if [ -n "$ONLY" ]; then
  MISSING=""
  for name in $ONLY; do
    # Local models are forbidden in the battery: refuse a targeted request that
    # points at such a test instead of quietly running (or silently dropping) it.
    case " $LOCAL_MODEL_TESTS " in
      *" $name "*)
        if [ "${LONGRUN_BATTERY_LOCAL:-0}" != "1" ]; then
          echo "=== battery: '$name' needs a LOCAL MODEL — forbidden in the battery. ==="
          echo "    Do it ONCE by hand in scratch (LONGRUN_BATTERY_LOCAL=1 python3 tests/acceptance/$name.py), then stop."
          exit 2
        fi
        ;;
    esac
    t="tests/acceptance/$name.py"
    [ -f "$t" ] || { MISSING="$MISSING $name"; continue; }
    LIST="$LIST $t"
  done
  if [ -n "$MISSING" ]; then
    echo "=== battery: unknown test(s):$MISSING (see tests/acceptance/) ==="
    exit 2
  fi
  if [ "${LONGRUN_BATTERY_UI:-1}" != "0" ]; then
    ADDED=0
    for name in $UI_GUARD; do
      case " $ONLY " in *" $name "*) continue ;; esac
      t="tests/acceptance/$name.py"
      [ -f "$t" ] || { echo "=== battery: UI guard test missing: $name ==="; exit 2; }
      LIST="$LIST $t"
      ADDED=$((ADDED + 1))
    done
    [ "$ADDED" -gt 0 ] && \
      echo "=== battery: + $ADDED UI guard test(s) (LONGRUN_BATTERY_UI=0 to skip) ==="
  fi
else
  for t in tests/acceptance/*.py; do
    name=$(basename "$t" .py)
    case " $NON_TESTS " in
      *" $name "*) continue ;;
    esac
    # Never part of the recurring gate (full or fast): see LOCAL_MODEL_TESTS above.
    case " $LOCAL_MODEL_TESTS " in
      *" $name "*)
        LM_SKIP=$((LM_SKIP + 1))
        continue
        ;;
    esac
    # Host-heavy worker-boot tests leave the parallel sweep for the single-worker
    # phase (HOST_WORKERS=0 drops them entirely). See WORKER_TESTS above.
    case " $WORKER_TESTS " in
      *" $name "*)
        if [ "$HOST_WORKERS" = "1" ]; then
          WORKER_LIST="$WORKER_LIST $t"
        else
          W_SKIP=$((W_SKIP + 1))
        fi
        continue
        ;;
    esac
    if [ "${LONGRUN_BATTERY_FULL:-0}" != "1" ]; then
      case " $SLOW_TESTS " in
        *" $name "*)
          SKIP=$((SKIP + 1))
          continue
          ;;
      esac
    fi
    LIST="$LIST $t"
  done
fi

# PIN LANES (2027-01-01, pin-design mandate): a pin whose header carries
# `# PIN-LANE: quarantine (<kind>)` (longrun.harness.pin_lib is the ONE
# reader of that header) still RUNS in every battery and its reds are
# REPORTED below — count, names, logs — but they never gate: the exit code
# and the FAILED list carry GATE pins only. Text-freeze and
# enumeration-ratchet drift is adjudicated in batch from the quarantine
# report (forge.py pins), not chased as a gate fire.
QUAR_STEMS=""
if [ -f "$ROOT/scripts/pin_lanes.py" ]; then
  QUAR_STEMS="$(python3 "$ROOT/scripts/pin_lanes.py" --quarantine-stems 2>/dev/null || true)"
fi
_is_quarantined() { case " $QUAR_STEMS " in *" $1 "*) return 0 ;; *) return 1 ;; esac }

# One isolated test run (its own throwaway data dirs).
#
# CONFINEMENT (2026-12-19): the WHOLE user-data home must live under `$2`. Every
# `LONGRUN_*_DIR` store knob is set, but the home ROOT itself was NOT — so with
# `LONGRUN_DATA_HOME` unset `paths.HOME_DIR` stayed the OPERATOR'S live `~/.longrun`
# and everything derived from it (TARGET_DATA_DIR, and WORKSPACES_DIR which has no
# per-store override) pointed at real user data. A test that created or deleted a
# workspace then wrote into the live home. `LONGRUN_DATA_HOME` + `LONGRUN_WORKSPACES_ROOT`
# close that hole; a new home-derived store knob belongs HERE in the same commit.
#
# LONGRUN_OFFLINE=1 is the LOCAL-MODEL KILLSWITCH, not a hint: with it set,
# `providers.reachable/probe/probe_model` refuse to open any socket, so no test
# can reach (let alone load) the machine's local model router. See LOCAL_MODEL_TESTS.
#
# ROUTING OVERLAY (2026-12-19): `routing._local_path()` defaults to the CHECKOUT's
# gitignored `config/routing.local.yaml`. A test that calls `routing.save_config`
# WITHOUT redirecting it thus writes the operator's live overlay, which then SHADOWS
# the shipped `config/routing.yaml` for every later test in the same checkout (never
# the case in a clean CI clone). `LONGRUN_ROUTING_OVERLAY` confines the overlay beside
# the home root, so no test reads or writes the checkout's overlay — the same
# confinement idea as the home root above.
#
# ONLY `LONGRUN_ROUTING_OVERLAY`, never `LONGRUN_ROUTING_LOCAL`: `_local_path()`
# prefers LOCAL over OVERLAY, so setting LOCAL here would SHADOW every test that
# redirects the (retired-name) OVERLAY to its OWN temp file — `5ba48c04a2d5`,
# `e4fec2011224`, `74cf68917061`, `68a8307f4e64` — and their save would land in the
# battery's dir instead, reddening them. OVERLAY is the knob those tests override;
# it is the one value the battery may set without changing their meaning.
#
# HOME TRIPWIRE (2026-12-19): the fix above closed ONE leak (the home root); a knob
# added later that derives from the home root, or a code path that ignores the knobs,
# would leak again. `tests/home_tripwire/sitecustomize.py` (on PYTHONPATH, armed by
# `LONGRUN_HOME_TRIPWIRE=1`) installs a `sys.addaudithook` that REFUSES any
# write/rename/delete under the operator's REAL `~/.longrun` — so ANY such leak fails
# the test LOUDLY instead of silently corrupting user data. It is a safety net: a
# clean run never triggers it.
_isolated_py() {           # $1 = test path, $2 = dir; returns the test's exit code
  PYTHONPYCACHEPREFIX="$PYC" \
  PYTHONPATH="$ROOT/tests/home_tripwire${PYTHONPATH:+:$PYTHONPATH}" \
  LONGRUN_HOME_TRIPWIRE=1 \
  LONGRUN_DATA_HOME="$2/home" \
  LONGRUN_DATA_DIR="$2/data" \
  LONGRUN_WORKSPACES_ROOT="$2/workspaces" \
  LONGRUN_CONFIG_DIR="$2/cfg" \
  LONGRUN_SESSIONS_DIR="$2/sessions" \
  LONGRUN_DB="$2/events.db" \
  LONGRUN_GRAPH_DIR="$2/graphs" \
  LONGRUN_EDITS_DIR="$2/edits" \
  LONGRUN_RUNS_DIR="$2/runs" \
  LONGRUN_ROLES_DIR="$2/roles" \
  LONGRUN_REMAINS_DIR="$2/remains" \
  LONGRUN_COSTS_DIR="$2/costs" \
  LONGRUN_THREADS_DIR="$2/threads" \
  LONGRUN_PRICES_FILE="$2/prices.json" \
  LONGRUN_MATRIX_SRC="$2/matrix_src" \
  LONGRUN_MATRIX_DOT="$2/matrix_dot" \
  LONGRUN_ROUTING_OVERLAY="$2/cfg/routing.overlay.yaml" \
  LONGRUN_CONFIG_OVERLAY_DIR="$2/overlays" \
  LONGRUN_OPTIMIZER=0 \
  LONGRUN_OFFLINE=1 \
  python3 "$1" > "$2/log" 2>&1
}
export -f _isolated_py

_run_one() {
  t="$1"
  name="$(basename "$t" .py)"
  d="$(mktemp -d "${TMPDIR:-/tmp}/sf-t-XXXXXX")"
  timing="${LONGRUN_BATTERY_TIMINGS:-0}"
  start_ms="$(date +%s%3N)"
  printf 'START %-42s %s\n' "$name" "$(date -u +%FT%TZ)" >> "$PROGRESS"
  mkdir -p "$d/cfg" "$d/overlays" "$d/sessions" "$d/graphs" "$d/edits" "$d/runs" \
           "$d/roles" "$d/remains" "$d/costs" "$d/threads" "$d/data" "$d/home" \
           "$d/workspaces" "$d/matrix_src" "$d/matrix_dot"
  _isolated_py "$t" "$d"
  test_status=$?
  # 2026-11-18 (release gate): a test killed by a SIGNAL (rc>128 — the 7 SIGSEGV of
  # the 15:13 full run) printed no PASS/FAIL at all, so the summary showed missing
  # slots and no file name. Name it, and give a crashed test ONE clean retry: every
  # one of those seven passes alone, so a signal is contention, not a verdict. A
  # second crash is reported as a crash and stays red.
  if [ "$test_status" -gt 128 ]; then
    first_sig=$((test_status - 128))
    printf 'CRASH %-42s signal=%s — retrying alone\n' "$name" "$first_sig"
    printf 'CRASH %-42s signal=%s retry\n' "$name" "$first_sig" >> "$PROGRESS"
    rm -rf "$d"
    d="$(mktemp -d "${TMPDIR:-/tmp}/sf-t-XXXXXX")"
    mkdir -p "$d/cfg" "$d/overlays" "$d/sessions" "$d/graphs" "$d/edits" "$d/runs" \
             "$d/roles" "$d/costs" "$d/threads" "$d/data" "$d/home" "$d/workspaces" \
             "$d/matrix_src" "$d/matrix_dot"
    _isolated_py "$t" "$d"
    test_status=$?
    if [ "$test_status" -eq 0 ]; then
      printf 'RETRY %-42s passed on a second run (first was signal=%s)\n' "$name" "$first_sig"
      printf 'RETRY %-42s signal=%s then pass\n' "$name" "$first_sig" >> "$PROGRESS"
    elif [ "$test_status" -gt 128 ]; then
      printf 'CRASH %-42s signal=%s (twice)\n' "$name" "$((test_status - 128))"
      echo 1 > "$RES/$name.crash"
    fi
  fi
  elapsed_ms=$(( $(date +%s%3N) - start_ms ))
  printf 'END   %-42s rc=%s %sms\n' "$name" "$test_status" "$elapsed_ms" >> "$PROGRESS"
  if [ "$timing" = "1" ]; then
    printf '%s\t%s\n' "$elapsed_ms" "$name" >> "$RES/timing"
  fi
  if [ "$test_status" -eq 0 ]; then
    echo 0 > "$RES/$name.rc"
  else
    echo 1 > "$RES/$name.rc"
    cp "$d/log" "$RES/$name.log"
  fi
  rm -rf "$d"
}
export -f _run_one
export PYC RES

# JOB COUNT WITH DESKTOP HEADROOM (2026-12-27): the old default `min(nproc,12)` assumed
# the box was the battery's alone. It is not — the X11/GNOME desktop shares the cores
# and the unified memory, so a 12-way sweep on nproc=20 pinned all 20 cores and OOM'd
# the GPU. The default now leaves two thirds of the box free: nproc/3, floor 2, cap 12.
# An EXPLICIT LONGRUN_BATTERY_JOBS still wins (the operator asked for it).
if [ -n "${LONGRUN_BATTERY_JOBS:-}" ]; then
  JOBS="$LONGRUN_BATTERY_JOBS"
else
  _NCPU="$(nproc 2>/dev/null || echo 4)"
  [ "$_NCPU" -ge 1 ] 2>/dev/null || _NCPU=4
  JOBS=$((_NCPU / 3))
  [ "$JOBS" -lt 2 ] && JOBS=2
  [ "$JOBS" -gt 12 ] && JOBS=12
fi

# DRYRUN: print the plan (jobs, priority, the two phases) and run NOTHING. It runs
# AFTER the lock and the priority re-exec, so it also proves serialisation and niceness.
if [ "${LONGRUN_BATTERY_DRYRUN:-0}" = "1" ]; then
  echo "DRYRUN"
  echo "PARALLEL_JOBS=$JOBS"
  echo "PRIORITY nice_cfg=${LONGRUN_BATTERY_NICE:-10} nice_eff=$(ps -o ni= -p "$$" | tr -d ' ')"
  for t in $LIST; do
    _n="$(basename "$t" .py)"
    if _is_quarantined "$_n"; then echo "PARALLEL $_n [quarantine]"; else echo "PARALLEL $_n"; fi
  done
  for t in $WORKER_LIST; do echo "SERIAL $(basename "$t" .py)"; done
  exit 0
fi

# shellcheck disable=SC2086
printf 'RUN   jobs=%s tests=%s serial=%s started=%s\n' \
  "$JOBS" "$(printf '%s\n' $LIST | wc -l)" "$(printf '%s\n' $WORKER_LIST | wc -l)" \
  "$(date -u +%FT%TZ)" >> "$PROGRESS"
[ -n "$LIST" ] && printf '%s\n' $LIST | xargs -P "$JOBS" -I {} bash -c '_run_one "$@"' _ {}
# SINGLE-WORKER PHASE: the host-heavy worker-boot tests, one at a time, so their real
# whisper/XTTS model loads never overlap each other or the parallel sweep.
if [ -n "$WORKER_LIST" ]; then
  printf 'PHASE serial-workers jobs=1 tests=%s started=%s\n' \
    "$(printf '%s\n' $WORKER_LIST | wc -l)" "$(date -u +%FT%TZ)" >> "$PROGRESS"
  printf '%s\n' $WORKER_LIST | xargs -P 1 -I {} bash -c '_run_one "$@"' _ {}
fi
if [ "${LONGRUN_BATTERY_TIMINGS:-0}" = "1" ] && [ -f "$RES/timing" ]; then
  echo "=== slowest tests (ms) ==="
  sort -nr "$RES/timing" | head -10
fi

# Aggregate
total=0
pass=0
fail=0
# `fail` is a COUNT, not a flag (2026-12-08): `fail=1` in the else branch printed
# "fail=1" for 30 red tests and for 1 alike, which is how an 18-test prose-pin
# regression hid behind a summary that read like a single flake. FAILED names the
# red tests (the summary's boolean), FAILURES_DIR keeps the per-test logs.
FAILED=""
QFAILED=""
qtotal=0
qpass=0
qfail=0
FAILURES_DIR="$RDIR/failures"
mkdir -p "$FAILURES_DIR"
for rc in "$RES"/*.rc; do
  [ -e "$rc" ] || continue
  _stem="$(basename "$rc" .rc)"
  # Quarantine lane: counted and reported, NEVER in the gate totals — the
  # `fail` the stamp/exit carry below is the GATE count from here on (the
  # stamp also records quarantine_fail/quarantine_total, so nothing is
  # hidden, it is just not a fire).
  if _is_quarantined "$_stem"; then
    qtotal=$((qtotal + 1))
    if [ "$(cat "$rc")" = "0" ]; then
      qpass=$((qpass + 1))
    else
      qfail=$((qfail + 1))
      QFAILED="$QFAILED $_stem"
      cp -f "${rc%.rc}.log" "$FAILURES_DIR/" 2>/dev/null || true
    fi
    continue
  fi
  total=$((total + 1))
  if [ "$(cat "$rc")" = "0" ]; then
    pass=$((pass + 1))
  else
    fail=$((fail + 1))
    FAILED="$FAILED $_stem"
    cp -f "${rc%.rc}.log" "$FAILURES_DIR/" 2>/dev/null || true
  fi
done
if [ "$qfail" -gt 0 ]; then
  printf '%s\n' $QFAILED > "$RDIR/quarantine.txt"
fi
for lg in "$RES"/*.log; do
  [ -e "$lg" ] || continue
  echo "===== $(basename "$lg" .log) ====="
  if [ -e "${lg%.log}.crash" ]; then
    echo "CRASH the test was killed by a signal before printing any assertion"
  fi
  grep -E "^FAIL" "$lg" | head -20
done

crashes=0
for cf in "$RES"/*.crash; do
  [ -e "$cf" ] && crashes=$((crashes + 1))
done

rm -rf "$TMP"

# LOAD / MEMORY PRESSURE (2026-12-27): record what the run cost the HOST beside the
# result, so a run that starved the desktop is visible instead of a bare GREEN.
LOAD1="$(cut -d' ' -f1 /proc/loadavg 2>/dev/null || echo n/a)"
PSI_MEM="$(grep -m1 '^some' /proc/pressure/memory 2>/dev/null | sed 's/^some //' || echo n/a)"
SWAP="$(free -m 2>/dev/null | awk '/^Swap:/{print $3"/"$2"M"}' || echo n/a)"
printf 'LOAD  load1=%s mem_pressure_some=%s swap=%s cpus=%s\n' \
  "$LOAD1" "${PSI_MEM:-n/a}" "${SWAP:-n/a}" "$(nproc 2>/dev/null || echo '?')" >> "$PROGRESS"

printf 'DONE  pass=%s total=%s fail=%s crashes=%s qfail=%s %s\n' \
  "$pass" "$total" "$fail" "$crashes" "$qfail" "$(date -u +%FT%TZ)" >> "$PROGRESS"

# Stamps: which gate ran, when, with what result. `.agent/logs/` is gitignored, so
# this is operator memory, not a shipped artifact. The last FULL run is what the
# rules use to decide whether a full battery is overdue.
STAMP_DIR="$ROOT/.agent/logs"
mkdir -p "$STAMP_DIR"
MODE="full"
[ "${LONGRUN_BATTERY_FULL:-0}" = "1" ] || MODE="fast"
[ -n "$ONLY" ] && MODE="targeted"
TREE_SHA_END="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
TREE_END_FIELD=""
[ "$TREE_SHA_END" != "${TREE_SHA%+dirty}" ] && TREE_END_FIELD=" tree_end=$TREE_SHA_END"
printf 'date=%s mode=%s pass=%s total=%s fail=%s crashes=%s tests=%s load1=%s tree=%s%s sel=%s gate_fail=%s quarantine_fail=%s quarantine_total=%s\n' \
  "$(date -u +%FT%TZ)" "$MODE" "$pass" "$total" "$fail" "$crashes" "${ONLY:-all}" "$LOAD1" \
  "$TREE_SHA" "$TREE_END_FIELD" "$SEL_KEY" "$fail" "$qfail" "$qtotal" \
  > "$STAMP_DIR/battery-last-run.txt"
if [ "$MODE" = "full" ]; then
  cp "$STAMP_DIR/battery-last-run.txt" "$STAMP_DIR/battery-last-full.txt"
fi

# Copy this run's artifacts into the dated `tests/results/<ts>/` folder (gitignored).
cp -f "$STAMP_DIR/battery-last-run.txt" "$RDIR/summary.txt" 2>/dev/null || true
cp -f "$PROGRESS" "$RDIR/progress.log" 2>/dev/null || true
cp -f "$RES"/*.log "$RDIR/failures/" 2>/dev/null || true
printf '%s\n' "$RDIR" > "$STAMP_DIR/battery-last-results-dir.txt"

if [ "$fail" -eq 0 ]; then
  NOTE=""
  [ "$SKIP" -gt 0 ] && NOTE="$NOTE · $SKIP heavy skipped (LONGRUN_BATTERY_FULL=1 to run)"
  [ "$LM_SKIP" -gt 0 ] && NOTE="$NOTE · $LM_SKIP local-model test(s) excluded"
  [ -n "$WORKER_LIST" ] && NOTE="$NOTE · $(printf '%s\n' $WORKER_LIST | wc -l) worker test(s) serialised"
  [ "$W_SKIP" -gt 0 ] && NOTE="$NOTE · $W_SKIP worker test(s) skipped (LONGRUN_BATTERY_WORKERS=0)"
  echo "=== battery: $pass/$total GREEN$NOTE ==="
else
  echo "=== battery: $pass/$total FAIL=$fail$([ "$crashes" -gt 0 ] && echo " · $crashes CRASHED") ==="
  echo "$FAILED" | tr ' ' '\n' | grep -v '^$' | head -20 | sed 's/^/  FAIL: /'
  [ "$fail" -gt 20 ] && echo "  ... and $((fail - 20)) more (all names in tests/results/<run>/failures/)"
fi
# Quarantine report: visible ALWAYS when the lane ran (count + red names),
# so a drift red is a batch-adjudication input, never a silent skip and
# never a gate fire.
if [ "$qtotal" -gt 0 ]; then
  echo "=== quarantine lane (non-blocking): $qpass/$qtotal green, $qfail red ==="
  if [ "$qfail" -gt 0 ]; then
    echo "$QFAILED" | tr ' ' '\n' | grep -v '^$' | sed 's/^/  QUARANTINE: /'
    echo "  (adjudicate in batch: python3 forge.py pins audit — logs in $FAILURES_DIR/)"
  fi
fi
echo "tree: $TREE_SHA$TREE_END_FIELD"

# Baseline compare (autodebug 20261230-1442): classify each failure as
# NEW FAIL (not in the base run) or KNOWN RED (already red at base), so a
# worktree report is self-attributing. Opt-in: LONGRUN_BATTERY_BASELINE=<dir>
# is a previous results dir (tests/results/<ts> with failures/), or
# LONGRUN_BATTERY_BASELINE=auto uses the newest OTHER results dir.
BASELINE_DIR="${LONGRUN_BATTERY_BASELINE:-}"
if [ -n "$BASELINE_DIR" ]; then
  if [ "$BASELINE_DIR" = "auto" ]; then
    BASELINE_DIR="$(ls -1dt "$ROOT"/tests/results/*/ 2>/dev/null | grep -v "^$RDIR" | head -1 || true)"
    BASELINE_DIR="${BASELINE_DIR%/}"
  fi
  if [ -n "$BASELINE_DIR" ] && [ -d "$BASELINE_DIR/failures" ]; then
    _new=0; _known=0; _new_list=""
    for _f in $FAILED; do
      if [ -f "$BASELINE_DIR/failures/$_f.log" ]; then
        _known=$((_known + 1))
      else
        _new=$((_new + 1)); _new_list="$_new_list $_f"
      fi
    done
    echo "baseline: $BASELINE_DIR — $_new NEW FAIL, $_known KNOWN RED"
    [ -n "$_new_list" ] && echo "  NEW FAIL:$_new_list" | tr ' ' '\n' | sed 's/^/  /'
    printf 'BASELINE base=%s new_fail=%s known_red=%s\n' "$BASELINE_DIR" "$_new" "$_known" >> "$PROGRESS"
  else
    echo "baseline: requested '$BASELINE_DIR' but no failures/ dir found there — skipped"
  fi
fi
LAST_FULL="$STAMP_DIR/battery-last-full.txt"
if [ -f "$LAST_FULL" ]; then
  echo "last full battery: $(cut -d' ' -f1 "$LAST_FULL")"
else
  echo "last full battery: never recorded"
fi
echo "progress log: $PROGRESS"
echo "results dir:  $RDIR"

# Live-file guard: fail the run if any test mutated operator-owned live files.
LIVE_MUTATED=""
[ "$(_live_hash "$LIVE_ROUTING")" != "$LIVE_ROUTING_BEFORE" ] && LIVE_MUTATED="$LIVE_MUTATED $LIVE_ROUTING"
[ "$(_live_hash "$LIVE_GR")" != "$LIVE_GR_BEFORE" ] && LIVE_MUTATED="$LIVE_MUTATED $LIVE_GR"
if [ -n "$LIVE_MUTATED" ]; then
  echo "=== battery: LIVE FILE MUTATED by a test:$LIVE_MUTATED (autodebug 20261219-1355) ==="
  fail=$((fail + 1))
fi
exit "$fail"
