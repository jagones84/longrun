#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (compaction settings are honoured: keep_recent is a floor and) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""36c883e529af — compaction settings are honoured: keep_recent is a floor and
target_pct is a share of the PRE-compaction prompt.

WHY (measured 2026-12-13, session `architect`, operator: *"compaction settings
not respected ... the compaction do 30K-25K ... also the remaining messages not
respected"*):
  * `config/compaction.local.yaml` held `target_pct: 20`, `keep_recent: 5`. A
    compaction of a 12-message transcript produced ONE message — the verbatim
    window was DROPPED (dropped=5, kept=0) — while the chat marker still claimed
    "kept the newest 5 messages verbatim". The over-budget loop dropped the
    `keep_recent` window instead of shrinking the (lossy) summary to make room.
  * `target_pct` was a share of the MODEL WINDOW. On a ~1M window 20% is ~208K,
    so the target never bound a 30K session: the setting did nothing.

Contract locked here:
  A `compact()` keeps the newest `keep_recent` messages AND the output fits the
    budget, by shrinking the SUMMARY, not the window (regression from `architect`);
  B the shrink is skipped when the budget cannot hold the window — there the
    summary (with its anchors) must survive (the older, deliberate contract);
  C the source bases `target_pct` on the PRE-compaction prompt on BOTH auto
    entries AND the manual action, and the manual action no longer uses the
    hidden `COMPACT_FORCE_RATIO`;
  D `keep_recent` is a hard FLOOR in `compact_session` (room never below the
    verbatim window + a minimum summary);
  E the chat marker reports the ACTUAL verbatim window kept (never a lie).

Deterministic: no model, no server, no network.
Run: python3 tests/acceptance/36c883e529af_compaction_settings_are_honoured_keep_recent_is_a_floor_and_target_pct_is_a_share_of_the_pre_compaction_prompt.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import context_engine as CE  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ── A · the verbatim window is a contract, not a hint ────────────────────────
# 12 messages (~1000 tok each), a summary bigger than the room: the exact
# architect shape. Before the fix this returned ONE message (dropped=5, kept=0).
_MSGS = [{"role": "user", "content": ("m%d " % i) + ("a" * 4000)} for i in range(12)]
_out, _st = CE.compact(_MSGS, 6109, keep_recent=5,
                       summarizer=lambda old: "SUMMARY " + ("s" * 30000), force=True)
check("A1 the newest keep_recent messages survive verbatim",
      len(_out) == 6 and _st.get("kept") == 5, (len(_out), _st.get("kept")))
check("A2 the window was NOT dropped", _st.get("dropped") == 0, _st.get("dropped"))
check("A3 the output still fits the budget", _st.get("output_tokens") <= 6109,
      _st.get("output_tokens"))
check("A4 the SUMMARY was shortened to make room (not the window)",
      _st.get("summary_shortened") is True, _st.get("summary_shortened"))
check("A5 the summary still leads and keeps its recognised prefix",
      _out[0].get("role") == "system" and CE._summary_body(_out[0]["content"]) is not None,
      (_out[0].get("role"), (_out[0].get("content") or "")[:60]))

# ── B · a budget that cannot hold the window leaves the summary intact ───────
# (The older contract: `combined_summary_p` prunes the front, the anchors are the
# tail. The window shrink must NOT fire here and gut the summary.)
_prev = {"role": "system", "content": CE.SUMMARY_PREFIX + "H" + "p" * 9000}
_b_out, _b_st = CE.compact(
    [_prev, {"role": "user", "content": "fresh turn"}, {"role": "user", "content": "keep me"}],
    50, keep_recent=1, summarizer=lambda fresh: "NEWTAIL" + "x" * 500, force=True)
check("B1 budget below the window: the summary was NOT shortened",
      not _b_st.get("summary_shortened"), _b_st.get("summary_shortened"))
check("B2 the fresh summary tail survives",
      "NEWTAIL" in (_b_out[0].get("content") or ""), (_b_out[0].get("content") or "")[-60:])

# ── C · source: the basis of target_pct, and the manual path ─────────────────
_API = open(os.path.join(REPO, "src", "longrun", "core", "httpapi.py"),
            encoding="utf-8").read()
_AGENT = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"),
              encoding="utf-8").read()
check("C1 the turn-start auto target is a share of the PRE-compaction prompt",
      'usage.get("tokens_used")' in _API
      and 'usage["budget_tokens"] * rllm.AUTOCOMPACT_TARGET_PCT' not in _API,
      "the window basis must be retired")
check("C2 the manual action honours target_pct (COMPACT_FORCE_RATIO retired)",
      "_sysp_tokens + current" in _API
      and "int(current * COMPACT_FORCE_RATIO)" not in _API,
      "the manual path must read the tuned setting, not the hidden ratio")
check("C3 the mid-turn auto target is a share of min(prompt, window), not the window",
      "_midturn_compact(sess, min(_used(), _budget), _budget)" in _AGENT
      and "prompt_tokens" in _AGENT.split("def _midturn_compact(")[1].split("def ")[0],
      "agent._midturn_compact")
check("C4 compact_session has a keep_recent FLOOR",
      "_MIN_SUMMARY_TOKENS" in _API and "messages[-int(keep_recent):]" in _API,
      "the room must never shrink below the verbatim window")

# ── D · the marker reports the ACTUAL window kept (honesty) ──────────────────
_MARK = _API[_API.find("def compact_session("):]
check("D1 the marker names the actual verbatim window kept",
      'stats.get("kept")' in _MARK and "kept verbatim" in _MARK,
      "a marker that claims 5 kept while keeping 0 is a lie")
check("D2 the marker no longer names the window basis for the target",
      "target %d%% of budget" not in _MARK,
      "the target is a share of the prompt now")

print("---")
print("36c883e529af: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
