#!/usr/bin/env python3
"""12c272647809 — hybrid tail: keep_recent MESSAGES expand to a token floor

WHY (converged with longrun's critique, 2026-12-15):
  * `keep_recent` counts MESSAGES, not turns — the shipped yaml comment said
    "turns", so an operator tuning it reasoned about the wrong unit.
  * A tail of N short messages can be a few hundred tokens: the count alone
    is not a floor. Measured live via /api/context (2026-12-15): system_tokens
    13,013–18,426 across 4 sessions — a verbatim-tail floor of ~15k tokens is
    the same order as the system prompt the tail sits beside.
  * The window cap existed only on the AUTO path (`prepare_session_for_turn`
    passes window_tokens); the MANUAL `/api/context/compact` route passed
    none, so the room floor could defeat the fold on a small window.

Contract: new policy key `keep_recent_min_tokens` (default 15000, 0 disables)
— the newest `keep_recent` messages are kept verbatim AND the tail is
expanded backwards until it holds at least that many tokens, never past the
window cap. All six sync points move together: config/compaction.yaml,
compaction_config._DEFAULTS + save() validation, settings.py section,
httpapi _COMPACTION_FIELDS + compaction_policy(), the WebUI combo guard,
and rllm's live accessor.

Run: python3 tests/acceptance/12c272647809_hybrid_tail_keep_recent_messages_expand_to_a_token_floor_capped_by_the_window_on_both_compaction_paths.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(p):
    with open(os.path.join(REPO, p), encoding="utf-8") as f:
        return f.read()


# ---- A) the six sync points ---------------------------------------------
from longrun.model import compaction_config as cc  # noqa: E402
from longrun.model import rllm  # noqa: E402

check("A1 _DEFAULTS carries the floor at 15000 tokens",
      cc._DEFAULTS.get("keep_recent_min_tokens") == 15000, cc._DEFAULTS.get("keep_recent_min_tokens"))
_YAML = _read("config/compaction.yaml")
check("A2 shipped yaml carries the key and stops calling keep_recent 'turns'",
      "keep_recent_min_tokens: 15000" in _YAML
      and "number of most-recent turns kept" not in _YAML
      and "most-recent messages" in _YAML, "")
check("A3 rllm exposes the live value under a clearly-named accessor",
      int(rllm.KEEP_RECENT_MIN_TOKENS) == 15000, rllm.KEEP_RECENT_MIN_TOKENS)

from longrun.core import settings as _settings  # noqa: E402
_sec = next((s for s in _settings.sections() if s.get("id") == "compaction"), {})
_field = next((f for f in _sec.get("fields", []) if f.get("path") == "keep_recent_min_tokens"), {})
check("A4 Settings section exposes it as tokens with the same range",
      _field.get("min") == 0 and _field.get("max") == 200000
      and "tokens" in str(_field.get("label") or ""), _field)

_API = _read("src/longrun/core/httpapi.py")
check("A5 _COMPACTION_FIELDS + compaction_policy() carry the key",
      '"keep_recent_min_tokens"' in _API.split("_COMPACTION_FIELDS")[1].split(")")[0]
      and '"keep_recent_min_tokens": int(cur["keep_recent_min_tokens"])' in _API, "")
_UI = _read("webui/assets/app/12-settings.js")
check("A6 the WebUI combo guard validates the floor field too",
      "keep_recent_min_tokens" in _UI.split("function _secComboError")[1].split("\n}")[0], "")

# ---- B) save() validation -------------------------------------------------
TMP = tempfile.mkdtemp(prefix="lr-hybrid-tail-")
_MAIN = os.path.join(TMP, "compaction.yaml")
_LOCAL = os.path.join(TMP, "compaction.local.yaml")
with open(_MAIN, "w", encoding="utf-8") as f:
    f.write("compaction:\n  trigger_pct: 70\n  target_pct: 30\n  keep_recent: 4\n")
cc._PATH, cc._LOCAL_PATH = _MAIN, _LOCAL
cc.reset_cache()
saved = cc.save(top_patch={"keep_recent_min_tokens": 9000})
check("B1 save() persists the floor through the overlay (top_patch ride-along)",
      int(saved["keep_recent_min_tokens"]) == 9000, saved.get("keep_recent_min_tokens"))
for _bad in (-1, 200001, "abc"):
    try:
        cc.save(top_patch={"keep_recent_min_tokens": _bad})
        _ok = False
    except (TypeError, ValueError):
        _ok = True
    check("B2 save() rejects floor %r" % (_bad,), _ok)
check("B3 a rejected save leaves the floor intact",
      int(cc.load(force=True)["keep_recent_min_tokens"]) == 9000)

# ---- C) the hybrid tail itself --------------------------------------------
from longrun.core import httpapi  # noqa: E402
from longrun.model import context_engine as CE  # noqa: E402

# 30 messages of ~100 tokens each.
_MSGS = [{"role": "user", "content": ("m%02d " % i) + ("x" * 396)} for i in range(30)]
_one = CE.count_tokens(_MSGS[0]["content"])
_keep, _tail = httpapi._hybrid_tail(_MSGS, 4, 10 * _one)
check("C1 count alone is not the floor: the tail expands past keep_recent messages",
      _keep > 4 and _tail >= 10 * _one, (_keep, _tail, _one))
check("C2 expansion stops at the floor (no runaway to the whole transcript)",
      _keep <= 12 and _tail < 11 * _one, (_keep, _tail))
_keep0, _tail0 = httpapi._hybrid_tail(_MSGS, 4, 0)
check("C3 floor 0 disables expansion (pure message count, the old behaviour)",
      _keep0 == 4 and _tail0 == 4 * _one, (_keep0, _tail0))
_keepc, _tailc = httpapi._hybrid_tail(_MSGS, 4, 10 * _one, cap_tokens=5 * _one)
check("C4 the window cap bounds the expanded tail",
      _tailc <= 5 * _one, (_keepc, _tailc))
_keepa, _taila = httpapi._hybrid_tail(_MSGS, 4, 10 ** 9)
check("C5 the tail never swallows the whole transcript (one message must fold)",
      _keepa <= len(_MSGS) - 1, (_keepa, _taila))

# ---- D) both paths get the window cap --------------------------------------
check("D1 the manual /api/context/compact route passes a window cap",
      "window_tokens=" in _API.split('if path == "/api/context/compact":')[1].split("if path ==")[0], "")
check("D2 compact_session derives the window when a caller passes none",
      "window_tokens is None" in _API and "context_budget" in _API, "")
check("D3 compact_session records the hybrid tail it used",
      'stats["keep_recent_messages"]' in _API and 'stats["tail_tokens"]' in _API, "")

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
