#!/usr/bin/env python3
"""73b303f8e0e6 — two more arXiv agent-harness gates: preset audit and assumption carry.

Sources (arXiv, 2026-11/12), one report-only checker per paper (rounds 179-180):
  * 2612.02442 Freehand — a harness decides "a great deal on the model's behalf …
    fixed before the model has seen the task"; a preset is a CRUTCH for a weak model
    and a CAGE for a frontier one; the light harness won "better, cheaper, and
    faster at the same time".                                     -> preset_audit
  * 2611.41417 No Reset — a persistent session has agents "carry unchecked assumptions
    into later ones"; managing accumulated experience is its own capability.
                                                                  -> assumption_carry

Contract:
  A) each module honours the checker CONTRACT (FORMAT + a public `audit(data) -> verdict`);
  B) preset_audit marks a harness-decided, non-overridable preset a CAGE for a
     frontier model and a CRUTCH (scaffolded) for a weak one, and an overridable
     preset a soft default; `dominance` needs better AND cheaper AND faster at once;
  C) assumption_carry names an assumption a later task relied on after an earlier
     task first set it, unless it was re-validated in between; `sequence_effect`
     reports the in-sequence drift;
  D) each group is wired into the CLI (`forge.py <group> FILE.json`) and `harness` lists it.

Deterministic: temp files, no model, no network, no server.
Run: python3 tests/acceptance/73b303f8e0e6_freehand_assumption_carry.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.harness.checks import assumption_carry as AC  # noqa: E402
from longrun.harness.checks import preset_audit as PA  # noqa: E402

TMP = tempfile.mkdtemp(prefix="sf-v1497-")
FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _cli(group, doc):
    path = os.path.join(TMP, group + ".json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    proc = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"), group, path],
                          cwd=REPO, capture_output=True, text=True)
    return proc.returncode, proc.stdout


# ── A · the checker contract ────────────────────────────────────────────────
check("A1 each module declares FORMAT",
      PA.FORMAT == "longrun-preset-audit/1" and AC.FORMAT == "longrun-assumption-carry/1")
check("A2 each module exposes a public audit(data)",
      all(callable(getattr(m, "audit", None)) for m in (PA, AC)))

# ── B · preset audit ────────────────────────────────────────────────────────
_b1 = PA.audit({"model_tier": "frontier",
                "presets": [{"name": "system-prompt", "kind": "prompt"},
                            {"name": "wall-clock", "kind": "timeout"}]})
check("B1 a frontier model with harness-decided presets is `caged`",
      _b1["verdict"] == "caged" and len(_b1["hard"]) == 2, json.dumps(_b1))
_b2 = PA.audit({"model_tier": "weak",
                "presets": [{"name": "system-prompt", "kind": "prompt"}]})
check("B2 the same preset for a weak model is the paper's crutch (`scaffolded`)",
      _b2["verdict"] == "scaffolded" and len(_b2["hard"]) == 1, json.dumps(_b2))
_b3 = PA.audit({"model_tier": "frontier",
                "presets": [{"name": "temperature", "kind": "other", "overridable": True},
                            {"name": "plan", "kind": "other", "decided_by": "model"}]})
check("B3 an overridable preset is soft and a model-chosen one is free -> `free`/`scaffolded`",
      _b3["verdict"] == "scaffolded" and _b3["soft"] and _b3["free"]
      and not _b3["hard"], json.dumps(_b3))
_b4 = PA.audit({"model_tier": "frontier", "presets": []})
check("B4 no presets at all is `free`", _b4["verdict"] == "free", json.dumps(_b4))
_b5 = PA.dominance({"baseline": {"score": 40.0, "cost": 2.0, "time": 100.0},
                    "candidate": {"score": 45.1, "cost": 1.02, "time": 70.0}})
check("B5 better AND cheaper AND faster is `dominant`",
      _b5["verdict"] == "dominant" and _b5["dominant"] is True, json.dumps(_b5))
_b6 = PA.dominance({"baseline": {"score": 40.0, "cost": 2.0, "time": 100.0},
                    "candidate": {"score": 45.0, "cost": 3.0, "time": 100.0}})
check("B6 better but pricier is a `tradeoff`, not a dominance claim",
      _b6["verdict"] == "tradeoff" and _b6["dominant"] is False, json.dumps(_b6))
_b7 = PA.dominance({"baseline": {"score": 40.0}})
check("B7 a half-recorded comparison is `insufficient-input`",
      _b7["verdict"] == "insufficient-input", json.dumps(_b7))

# ── C · assumption carry ────────────────────────────────────────────────────
_c1 = AC.audit({"tasks": [{"id": "t1", "assumptions": ["the repo uses pytest", "service on :8790"]},
                          {"id": "t2", "assumptions": ["the repo uses pytest"]}]})
check("C1 an assumption relied on again without re-validation is a `stale-carry`",
      _c1["verdict"] == "stale-carry" and _c1["carried"][0]["assumption"] == "the repo uses pytest"
      and _c1["carried"][0]["relied_at"] == ["t2"], json.dumps(_c1))
_c2 = AC.audit({"tasks": [{"id": "t1", "assumptions": ["the repo uses pytest"]},
                          {"id": "t2", "assumptions": ["the repo uses pytest"]}],
                "revalidated": [{"task": "t2", "assumption": "the repo uses pytest"}]})
check("C2 a re-validated carry is `clean`", _c2["verdict"] == "clean", json.dumps(_c2))
_c3 = AC.audit({"tasks": [{"id": "t1", "assumptions": ["a fresh fact"]}]})
check("C3 a session with no second use is `clean`", _c3["verdict"] == "clean", json.dumps(_c3))
_c4 = AC.sequence_effect({"models": [{"name": "m1", "isolated": 60.0, "in_sequence": 54.1},
                                     {"name": "m2", "isolated": 50.0, "in_sequence": 50.2}]})
check("C4 a model that loses ground in sequence is named",
      _c4["verdict"] == "degrades" and _c4["degrades"] == ["m1"] and _c4["mean_delta"] is not None,
      json.dumps(_c4))

# ── D · the CLI wiring ──────────────────────────────────────────────────────
_rc, _out = _cli("presets", {"model_tier": "frontier",
                             "presets": [{"name": "p", "kind": "prompt"}]})
check("D1 `forge.py presets` exits 1 on a cage", _rc == 1 and '"caged"' in _out, (_rc, _out[:160]))
_rc2, _ = _cli("presets", {"model_tier": "frontier",
                           "presets": [{"name": "p", "kind": "prompt", "overridable": True}]})
check("D2 `forge.py presets` exits 0 for a soft default", _rc2 == 0, _rc2)
_rc3, _out3 = _cli("carryover", {"tasks": [{"id": "t1", "assumptions": ["x"]},
                                           {"id": "t2", "assumptions": ["x"]}]})
check("D3 `forge.py carryover` exits 1 on a stale carry",
      _rc3 == 1 and '"stale-carry"' in _out3, (_rc3, _out3[:160]))
_listing = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"), "harness"],
                          cwd=REPO, capture_output=True, text=True).stdout
check("D4 `forge.py harness` lists the two new groups",
      all(g in _listing for g in ("presets", "carryover")), _listing[-200:])

# ── S · source locks ────────────────────────────────────────────────────────
_src = open(os.path.join(SRC, "longrun", "core", "forge.py"), encoding="utf-8").read()
check("S1 the handlers and subparsers exist",
      all(("def cmd_" + n) in _src for n in ("preset", "carry"))
      and all(('sub.add_parser("%s"' % g) in _src for g in ("presets", "carryover")))
check("S2 the two groups are round-derived (so `harness` lists them)",
      all(("Round %d (arXiv:261" % n) in _src for n in (179, 180)))

print("---")
ok = sum(1 for c in CHECKS if c not in FAILED)
print("%d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
