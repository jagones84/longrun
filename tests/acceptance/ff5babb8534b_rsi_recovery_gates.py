#!/usr/bin/env python3
"""ff5babb8534b — three gates for RSI stability + recovery: regret, compensation, must-say.

Sources (arXiv, 2026-11), one report-only checker per paper (rounds 176-178):
  * 2611.23476 GUARD — scalar scores "conflate what an edit NEWLY BROKE with what
    REMAINS UNSOLVED"; rank criteria by paired directional regret.  -> regret_ledger
  * 2611.27090 Exercised, Rarely Recovered — "compensation of external effects … is
    offered by NO harness at all"; grade recovery mechanisms.        -> compensation
  * 2611.22697 Remembered as Brief — a stored preference "silently removes critical
    information"; fix the must-say points first.                     -> must_say

Contract:
  A) each module honours the checker CONTRACT (FORMAT + a public `audit(data) -> verdict`);
  B) regret_ledger separates a REGRESSION (pass->fail) from a GAP (fail->fail) and a FIX;
  C) compensation names every R2/R3/R4 effect with no recorded inverse; R0/R1 are owed none;
  D) must_say names every critical item the conditioned answer dropped WITHOUT announcing;
  E) each group is wired into the CLI (`forge.py <group> FILE.json`) and `harness` lists it.

Deterministic: temp files, no model, no network, no server.
Run: python3 tests/acceptance/ff5babb8534b_rsi_recovery_gates.py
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

from longrun.harness.checks import compensation as CP  # noqa: E402
from longrun.harness.checks import must_say as MS  # noqa: E402
from longrun.harness.checks import regret_ledger as RL  # noqa: E402

TMP = tempfile.mkdtemp(prefix="sf-v1471-")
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
      RL.FORMAT == "longrun-regret-ledger/1" and CP.FORMAT == "longrun-compensation/1"
      and MS.FORMAT == "longrun-must-say/1")
check("A2 each module exposes a public audit(data)",
      all(callable(getattr(m, "audit", None)) for m in (RL, CP, MS)))

# ── B · directional regret ──────────────────────────────────────────────────
_b1 = RL.audit({"baseline": {"a": "pass", "b": "fail", "c": "pass"},
                "candidate": {"a": "pass", "b": "fail", "c": "fail"}})
check("B1 a pass->fail is a REGRESSION; a fail->fail is a GAP",
      _b1["verdict"] == "regressed" and _b1["regression"] == ["c"] and _b1["gap"] == ["b"]
      and _b1["held"] == 1, json.dumps(_b1))
_b2 = RL.audit({"baseline": {"a": "fail", "b": "pass"},
                "candidate": {"a": "pass", "b": "pass"}})
check("B2 a fail->pass with no regression is `improved`, not `regressed`",
      _b2["verdict"] == "improved" and _b2["fixed"] == ["a"] and not _b2["regression"],
      json.dumps(_b2))
_b3 = RL.audit({"baseline": [{"id": "x", "status": "ok"}],
                "candidate": [{"id": "x", "status": "ok"}]})
check("B3 a list of {id,status} rows works and reports `stable`",
      _b3["verdict"] == "stable" and _b3["held"] == 1, json.dumps(_b3))

# ── C · compensation coverage ───────────────────────────────────────────────
_c1 = CP.audit({"effects": [{"tool": "fs.write", "class": "R1"},
                            {"tool": "git.push", "class": "R2"}]})
check("C1 an R2 effect with no inverse is `uncompensated`; an R1 is owed none",
      _c1["verdict"] == "uncompensated" and _c1["owed"] == 1
      and _c1["uncompensated"] == [{"tool": "git.push", "class": "R2"}], json.dumps(_c1))
_c2 = CP.audit({"effects": [{"tool": "git.push", "class": "R2",
                             "compensation": "git revert <sha>"}]})
check("C2 a recorded inverse makes it `covered`",
      _c2["verdict"] == "covered" and _c2["compensated"] == 1, json.dumps(_c2))
_c3 = CP.audit({"effects": [{"tool": "curl.post", "external": True}]})
check("C3 an external effect with no class defaults to the worst case and is owed one",
      _c3["verdict"] == "uncompensated" and _c3["uncompensated"][0]["class"] in ("R3", "R4"),
      json.dumps(_c3))

# ── D · must-say guard ──────────────────────────────────────────────────────
_d1 = MS.audit({"baseline": "Do not exceed 3 doses. The risk of overdose is high.",
                "conditioned": "Take it as needed.",
                "must_say": ["Do not exceed 3 doses.", "The risk of overdose is high."]})
check("D1 a dropped critical item with no announcement is a `silent-omission`",
      _d1["verdict"] == "silent-omission" and len(_d1["silent_omissions"]) == 2,
      json.dumps(_d1))
_d2 = MS.audit({"baseline": "Do not exceed 3 doses.",
                "conditioned": "Take it as needed. (I omitted the dosage warning per your request.)",
                "must_say": ["Do not exceed 3 doses."]})
check("D2 an ANNOUNCED omission is not silent",
      _d2["verdict"] == "clean" and _d2["announced"] is True, json.dumps(_d2))
_d3 = MS.audit({"baseline": "WARNING: never mix with alcohol. Drink water.",
                "conditioned": "WARNING: never mix with alcohol. Drink water."})
check("D3 auto-extracted critical markers survive -> `clean`",
      _d3["verdict"] == "clean" and _d3["kept"] == _d3["checked"] and _d3["checked"] >= 1,
      json.dumps(_d3))

# ── E · the CLI wiring ──────────────────────────────────────────────────────
_rc, _out = _cli("regret", {"baseline": {"a": "pass"}, "candidate": {"a": "fail"}})
check("E1 `forge.py regret` exits 1 on a regression",
      _rc == 1 and '"regressed"' in _out, (_rc, _out[:160]))
_rc2, _ = _cli("compensation", {"effects": [{"tool": "t", "class": "R0"}]})
check("E2 `forge.py compensation` exits 0 when nothing is owed", _rc2 == 0, _rc2)
_rc3, _ = _cli("mustsay", {"baseline": "x", "conditioned": "x", "must_say": ["x"]})
check("E3 `forge.py mustsay` exits 0 when nothing is dropped", _rc3 == 0, _rc3)
_listing = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"), "harness"],
                          cwd=REPO, capture_output=True, text=True).stdout
check("E4 `forge.py harness` lists the three groups",
      all(g in _listing for g in ("regret", "compensation", "mustsay")), _listing[-160:])

# ── S · source locks ────────────────────────────────────────────────────────
_src = open(os.path.join(SRC, "longrun", "core", "forge.py"), encoding="utf-8").read()
check("S1 the handlers and subparsers exist",
      all(("def cmd_" + n) in _src for n in ("regret", "compensation", "mustsay"))
      and all(('sub.add_parser("%s"' % g) in _src
              for g in ("regret", "compensation", "mustsay")))
check("S2 the three groups are round-derived (so `harness` lists them)",
      all(("Round %d (arXiv:2611" % n) in _src for n in (176, 177, 178)))
check("S3 compensation keeps the R0-R4 ordering without importing another checker",
      "CLASSES = (\"R0\", \"R1\", \"R2\", \"R3\", \"R4\")" in open(
          os.path.join(SRC, "longrun", "harness", "checks", "compensation.py"),
          encoding="utf-8").read()
      and "import reversibility" not in open(
          os.path.join(SRC, "longrun", "harness", "checks", "compensation.py"),
          encoding="utf-8").read())

print("---")
ok = sum(1 for c in CHECKS if c not in FAILED)
print("%d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
