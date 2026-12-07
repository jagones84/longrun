#!/usr/bin/env python3
"""e3bbbe48db0b — an unknown tunable key in `tools.yaml` is NAMED, not silently ignored.

Source: arXiv:2603.20847, "Engineering Pitfalls in AI Coding Tools" (a manual study
of 3.8K real bugs in Claude Code, Codex and Gemini CLI): **36.9% of the bugs stem
from API, integration or CONFIGURATION errors** — the single largest root-cause
class. Longrun's tunables (`context`/`shell`/`webhooks`/`telegram`/`limits`) are
read through one chain (`context_limits`), and a key that is not a known key was
IGNORED without a word: a typo like `graph_orphan_dayz` did nothing and looked like
a working setting. The live `tools.yaml` sections match their DEFAULTS EXACTLY
(verified 2026-12-01: 22/22, 4/4, 6/6, 10/10, 44/44), so the DEFAULTS dict IS the
schema and `unknown_keys` can name the typo with a nearest-key hint. The
diagnostics (`_configuration`) now surface it as `config.unknown_key`.

  A  the shipped config has NO unknown keys (the reporter never false-positives)
  B  a typo'd key IS named, with the nearest known key as a hint
  C  a valid key beside a typo is not flagged
  D  a key with no close match is named with no hint
  E  every tunables section has a DEFAULTS key set (the schema exists)
  F  the diagnostics surface is quiet on a correct config and lists the key on a bad one

Deterministic: pure functions + temp dirs, no server, no model, no network.
Run: python3 tests/acceptance/e3bbbe48db0b_unknown_config_key.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1392-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("sessions", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.model import context_limits as cl     # noqa: E402
from longrun.core import diagnostics                # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _by_key(rows):
    return {r["key"]: r for r in rows}


# ── A · the shipped config is clean ─────────────────────────────────────────
live = cl.unknown_keys()
check("A1 the shipped tools.yaml has NO unknown keys", live.get("unknown") == [], live.get("unknown"))
check("A2 the reporter always answers ok", live.get("ok") is True)

# ── E · the schema exists per section ───────────────────────────────────────
check("E1 SECTION_DEFAULTS covers the five tunables sections",
      set(cl.SECTION_DEFAULTS) == {"context", "shell", "webhooks", "telegram", "limits"},
      sorted(cl.SECTION_DEFAULTS))
check("E2 every section's DEFAULTS is a non-empty dict",
      all(isinstance(v, dict) and v for v in cl.SECTION_DEFAULTS.values()))

# ── B + C · a typo is named, a valid key beside it is not ───────────────────
bad = cl.unknown_keys({"limits": {"graph_orphan_days": 14,
                                  "graph_orphan_dayz": 1,
                                  "offload_keep_files": 3}})
rows = _by_key(bad["unknown"])
check("B1 a typo'd key is named", "graph_orphan_dayz" in rows, list(rows))
check("B2 the nearest known key is suggested",
      rows.get("graph_orphan_dayz", {}).get("near") == "graph_orphan_days",
      rows.get("graph_orphan_dayz"))
check("C1 a VALID key beside the typo is NOT flagged",
      "graph_orphan_days" not in rows and "offload_keep_files" not in rows, list(rows))

# ── D · no close match → no hint ────────────────────────────────────────────
far = cl.unknown_keys({"context": {"zzz_totally_unrelated": 1}})
frow = _by_key(far["unknown"]).get("zzz_totally_unrelated", {})
check("D1 a key with no close match is named, no hint",
      frow.get("section") == "context" and frow.get("near") == "", frow)

# ── F · the diagnostics surface ─────────────────────────────────────────────
check("F1 the diagnostics surface is QUIET on the correct config",
      diagnostics._unknown_tunable_issues() == [], diagnostics._unknown_tunable_issues())

# Inject a typo through the ONE source the reporter reads: monkeypatch the setter
# is not exposed, so prove the ISSUE shape from the unit that builds it.
import longrun.model.context_limits as _cl  # noqa: E402
_orig = _cl.unknown_keys
_cl.unknown_keys = lambda sections=None: {"ok": True, "unknown": [
    {"section": "limits", "key": "graph_orphan_dayz", "near": "graph_orphan_days"}]}
try:
    iss = diagnostics._unknown_tunable_issues()
finally:
    _cl.unknown_keys = _orig
check("F2 a typo becomes a `config.unknown_key` issue naming the key + hint",
      len(iss) == 1 and iss[0].get("code") == "config.unknown_key"
      and "graph_orphan_dayz" in iss[0].get("message", "")
      and "graph_orphan_days" in iss[0].get("message", ""), iss)

print("---")
ok = len(CHECKS) - len(FAILED)
print("e3bbbe48db0b: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
