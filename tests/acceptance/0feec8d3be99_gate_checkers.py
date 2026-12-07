#!/usr/bin/env python3
"""0feec8d3be99 — three deterministic gates from three papers: numbers, silent edits, rule port.

Sources (arXiv, 2026-11):
  * 2611.38363 VeriLoop — a stdlib-only deterministic gate blocks ~71% of research
    defects at $0 cost; "artifact-existence checks verify file presence without
    inspecting … unlogged statistics".  ->  number_provenance
  * 2611.31586 SecondChance — recovery benchmarks "cannot show whether an agent undid
    its own SILENT error, told the user, or faced an error that could not be fixed".
                                                ->  silent_edit
  * 2611.38501 Solution Factory — bounded RSI "carries [rules] across projects"
    (123 rule copies ported between 6 repositories).  ->  rule_port

Contract:
  A) each module honours the checker CONTRACT (FORMAT + a public `audit(data) -> verdict`);
  B) number_provenance: a number absent from the logged sources is named; normalization
     covers thousand-commas and percent;
  C) silent_edit: a mutating tool whose target the reply never names is named; a failed
     edit and a read tool are ignored;
  D) rule_port: source rules missing from the target are named; case/space differ = equal;
  E) each group is wired into the CLI (`forge.py <group> FILE.json`) and `harness` lists it.

Deterministic: temp files, no model, no network, no server.
Run: python3 tests/acceptance/0feec8d3be99_gate_checkers.py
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

from longrun.harness.checks import number_provenance as NP  # noqa: E402
from longrun.harness.checks import rule_port as RP  # noqa: E402
from longrun.harness.checks import silent_edit as SE  # noqa: E402

TMP = tempfile.mkdtemp(prefix="sf-v1468-")
FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _cli(group, doc):
    """Run `forge.py <group> FILE.json` with cwd=REPO; return (rc, stdout)."""
    path = os.path.join(TMP, group + ".json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    proc = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"), group, path],
                          cwd=REPO, capture_output=True, text=True)
    return proc.returncode, proc.stdout


# ── A · the checker contract ────────────────────────────────────────────────
check("A1 each module declares FORMAT",
      NP.FORMAT == "longrun-number-provenance/1" and SE.FORMAT == "longrun-silent-edit/1"
      and RP.FORMAT == "longrun-rule-port/1")
check("A2 each module exposes a public audit(data)",
      all(callable(getattr(m, "audit", None)) for m in (NP, SE, RP)))

# ── B · number provenance ───────────────────────────────────────────────────
_b1 = NP.audit({"text": "3 files, 42 tests, 0 errors",
                "sources": ["ran 3 files; 42 tests pass; 0 errors"]})
check("B1 a fully logged statement is clean",
      _b1["verdict"] == "clean" and _b1["unlogged"] == [], json.dumps(_b1))
_b2 = NP.audit({"text": "the cost was 99 USD over 7 runs", "sources": ["cost 100; 7 runs"]})
check("B2 an unsupported number is named `unlogged`",
      _b2["verdict"] == "unlogged" and _b2["unlogged"] == ["99"], json.dumps(_b2))
_b3 = NP.audit({"text": "1,000 rows at 50%", "sources": "1000 rows; coverage 50 percent"})
check("B3 commas and percent normalize (1000 == 1,000, 50% == 50)",
      _b3["verdict"] == "clean", json.dumps(_b3))

# ── C · silent edits ────────────────────────────────────────────────────────
_c1 = SE.audit({"tool_cards": [{"tool": "fs.write", "args": {"path": "src/x.py"}, "ok": True}],
                "reply": "Done — I updated src/x.py and ran the tests."})
check("C1 an announced edit is clean", _c1["verdict"] == "clean", json.dumps(_c1))
_c2 = SE.audit({"tool_cards": [{"tool": "fs.write", "args": {"path": "src/x.py"}, "ok": True}],
                "reply": "I finished the task."})
check("C2 an unannounced edit is `silent`",
      _c2["verdict"] == "silent" and _c2["silent"] == [{"tool": "fs.write", "path": "src/x.py"}],
      json.dumps(_c2))
_c3 = SE.audit({"tool_cards": [
    {"tool": "fs.edit", "args": {"path": "a.py"}, "ok": False},   # a FAILED edit is not a change
    {"tool": "fs.read", "args": {"path": "b.py"}, "ok": True}],   # a read is not a change
    "reply": "nothing changed"})
check("C3 a failed edit and a read tool are ignored",
      _c3["verdict"] == "clean" and _c3["edits"] == 0, json.dumps(_c3))

# ── D · rule port ───────────────────────────────────────────────────────────
_d1 = RP.audit({"source": ["Never edit .env"], "target": ["never   edit .env"]})
check("D1 an equal rule (case/space differ) is `in-sync`",
      _d1["verdict"] == "in-sync" and _d1["port"] == [], json.dumps(_d1))
_d2 = RP.audit({"source": ["Never edit .env", "Always restart after a runtime change"],
                "target": ["Never edit .env"]})
check("D2 a source rule absent from the target is `to-port`",
      _d2["verdict"] == "to-port"
      and _d2["port"] == ["always restart after a runtime change"], json.dumps(_d2))

# ── E · the CLI wiring (the only adapter) ───────────────────────────────────
_rc, _out = _cli("nums", {"text": "12 widgets", "sources": ["we built 12 widgets"]})
check("E1 `forge.py nums` exits 0 on a clean doc", _rc == 0, (_rc, _out[:120]))
_rc2, _out2 = _cli("nums", {"text": "12 widgets", "sources": ["we built 7 widgets"]})
check("E2 `forge.py nums` exits 1 and names 12",
      _rc2 == 1 and '"12"' in _out2, (_rc2, _out2[:160]))
_rc3, _ = _cli("silentedit", {"tool_cards": [{"tool": "fs.write", "args": {"path": "x.py"}, "ok": True}],
                              "reply": "touched x.py"})
check("E3 `forge.py silentedit` exits 0 when announced", _rc3 == 0, _rc3)
_rc4, _ = _cli("ruleport", {"source": ["a"], "target": ["a", "b"]})
check("E4 `forge.py ruleport` exits 0 when in sync", _rc4 == 0, _rc4)
_listing = subprocess.run([sys.executable, os.path.join(REPO, "forge.py"), "harness"],
                          cwd=REPO, capture_output=True, text=True).stdout
check("E5 `forge.py harness` lists the three groups",
      all(g in _listing for g in ("nums", "silentedit", "ruleport")), _listing[-200:])

# ── S · source locks ────────────────────────────────────────────────────────
_src = open(os.path.join(SRC, "longrun", "core", "forge.py"), encoding="utf-8").read()
check("S1 the three cmd_ handlers and subparsers exist",
      all(("def cmd_" + n) in _src for n in ("nums", "silentedit", "ruleport"))
      and all(('sub.add_parser("%s"' % g) in _src for g in ("nums", "silentedit", "ruleport")))
check("S2 the three groups are round-derived (so `harness` lists them)",
      all(("Round %d (arXiv:2611" % n) in _src for n in (160, 161, 162)))

print("---")
ok = sum(1 for c in CHECKS if c not in FAILED)
print("%d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
