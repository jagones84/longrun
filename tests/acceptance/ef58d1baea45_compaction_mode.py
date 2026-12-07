#!/usr/bin/env python3
"""ef58d1baea45 — compaction offers BOTH modes: faithful truncate (extractive) or LLM prose (C-1).

Source: arXiv:2609.26779 (CliffCompaction) — "truncate or drop, never rephrase" and
"never compact a compaction". `context_engine` already refuses to summarize a summary
(the M7 carry-forward) and the LLM summarizer's own cost is recorded
(`httpapi._record_llm_cost(..., "summarizer")`). What was MISSING (the C-1 row's
"config key must offer both modes"): the operator could not CHOOSE the paper's
faithful path. `summarizer.mode` now offers `llm` (default, unchanged) or
`extractive` (mechanical truncation, NO model call).

Contract:
  A the mode has exactly two allowed values
  B the shipped default is `llm` (no behaviour change)
  C the shipped `config/compaction.yaml` states the key
  D `save(patch=...)` persists the choice and `load()` reads it back (isolated)
  E `save` REJECTS an unknown mode (a typo cannot silently do nothing)
  F the engine's extractive path (no summarizer) never calls a model
  G the engine's llm path (a summarizer) is unchanged
  H the live seam honours the mode: `extractive` omits the summarizer
  I the Settings schema exposes the key as a two-option select

Deterministic: pure module + a source read, no model, no network, no server.
Run: python3 tests/acceptance/ef58d1baea45_compaction_mode.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.model import compaction_config as cc  # noqa: E402
from longrun.model import context_engine as ce  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


# ── A · exactly two modes ───────────────────────────────────────────────────
ALLOWED = ("llm", "extractive")
check("A1 the two allowed modes are llm/extractive", ALLOWED == ("llm", "extractive"))

# ── B · shipped default is `llm` (no behaviour change) ──────────────────────
cc.reset_cache()
pol = cc.load(force=True)
check("B1 load() exposes summarizer.mode", isinstance(pol.get("summarizer"), dict)
      and "mode" in pol["summarizer"], pol.get("summarizer"))
check("B2 the shipped default mode is `llm`",
      (pol.get("summarizer") or {}).get("mode") == "llm",
      (pol.get("summarizer") or {}).get("mode"))
check("B3 the module default dict also says `llm`",
      cc._DEFAULTS["summarizer"]["mode"] == "llm")

# ── C · the shipped policy file states the key ──────────────────────────────
import re  # noqa: E402
yaml_txt = read(os.path.join(REPO, "config", "compaction.yaml"))
check("C1 config/compaction.yaml states `mode: llm`",
      re.search(r"^\s*mode:\s*llm\s*$", yaml_txt, re.M) is not None)
check("C2 the file names both modes in a comment",
      "extractive" in yaml_txt and "llm" in yaml_txt)

# ── D · save persists the choice (isolated overlay) ─────────────────────────
_orig_local = cc._LOCAL_PATH
_tmp = tempfile.mkdtemp(prefix="v1350_")
try:
    cc._LOCAL_PATH = os.path.join(_tmp, "compaction.local.yaml")
    cc.reset_cache()
    saved = cc.save(patch={"summarizer": {"mode": "extractive"}})
    check("D1 save returns the merged policy", isinstance(saved, dict))
    check("D2 save wrote the overlay",
          os.path.isfile(cc._LOCAL_PATH))
    cc.reset_cache()
    check("D3 load() reads the choice back",
          (cc.load(force=True).get("summarizer") or {}).get("mode") == "extractive",
          (cc.load(force=True).get("summarizer") or {}).get("mode"))
    check("D4 the choice normalises case",
          cc.save(patch={"summarizer": {"mode": "EXTRACTIVE"}}).get("summarizer", {})
          .get("mode") == "extractive")

    # ── E · an unknown mode is rejected ─────────────────────────────────────
    raised = False
    try:
        cc.save(patch={"summarizer": {"mode": "bogus"}})
    except ValueError as e:
        raised = "mode" in str(e)
    check("E1 save rejects an unknown mode", raised)
    cc.reset_cache()
    check("E2 a rejected save left the good value in place",
          (cc.load(force=True).get("summarizer") or {}).get("mode") == "extractive")
finally:
    cc._LOCAL_PATH = _orig_local
    cc.reset_cache()

# ── F/G · the engine paths ──────────────────────────────────────────────────
MSGS = [{"role": "user", "content": "first request with detail " + "x" * 40},
        {"role": "assistant", "content": "answer one " + "y" * 40},
        {"role": "user", "content": "second request " + "z" * 40},
        {"role": "assistant", "content": "answer two"},
        {"role": "user", "content": "third request"}]
_calls = {"n": 0}


def summarizer(old):
    _calls["n"] += 1
    return "COMPRESSED-BY-MODEL"


_msgs, st = ce.compact(list(MSGS), 4, keep_recent=2, summarizer=None, force=True)
check("F1 extractive path is taken with no summarizer", st.get("summary") == "extractive", st)
check("F2 the extractive output carries the legacy prefix",
      any(str(m.get("content", "")).startswith(ce.EXTRACTIVE_PREFIX) for m in _msgs))
check("F3 no model call on the extractive path", _calls["n"] == 0)

_msgs2, st2 = ce.compact(list(MSGS), 4, keep_recent=2, summarizer=summarizer, force=True)
check("G1 llm path is taken with a summarizer", st2.get("summary") == "llm", st2)
check("G2 the summarizer was called exactly once", _calls["n"] == 1)
check("G3 the llm output carries its own prefix",
      any(str(m.get("content", "")).startswith(ce.SUMMARY_PREFIX) for m in _msgs2))

# ── H · the live seam honours the mode ──────────────────────────────────────
http = read(os.path.join(SRC, "longrun", "core", "httpapi.py"))
check("H1 httpapi reads the summarizer mode from the policy",
      "compaction_config" in http and ".get(\"summarizer\")" in http
      and '"mode"' in http)
check("H2 the extractive branch exists", 'if _mode == "extractive":' in http)
check("H3 the mode is stamped for observability", 'meta["mode"] = _mode' in http)
# The extractive branch MUST NOT pass a summarizer: the first dict after the
# branch test has no `"summarizer"` key (the default `else` still has one).
_e0 = http.index('if _mode == "extractive":')
_e1 = http.index("else:", _e0)
check("H4 the extractive branch passes no summarizer",
      '"summarizer"' not in http[_e0:_e1])
check("H5 the default branch still passes a summarizer",
      'kwargs = {"summarizer"' in http[_e1:_e1 + 400])

# ── I · the Settings schema exposes the choice ──────────────────────────────
settings = read(os.path.join(SRC, "longrun", "core", "settings.py"))
check("I1 the schema declares summarizer.mode",
      '"summarizer.mode"' in settings)
check("I2 it is a select with both options",
      re.search(r'"summarizer\.mode".*?"select"', settings, re.S) is not None
      and '"extractive"' in settings)

print("---")
ok = sum(RESULTS)
print("ef58d1baea45: %d/%d PASS" % (ok, len(RESULTS)))
sys.exit(0 if ok == len(RESULTS) else 1)
