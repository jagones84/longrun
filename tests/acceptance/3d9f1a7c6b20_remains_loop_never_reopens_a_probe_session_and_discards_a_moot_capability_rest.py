#!/usr/bin/env python3
"""3d9f1a7c6b20 — the REMAINS loop never reopens a PROBE session, and discards a
MOOT capability rest.

Deterministic — no model, no server, no network. Regression for the live probe of
2026-12-31 (session 65a6279356d1, "OBSPROBE"): it closed a turn with a REMAINS
block ("routing.vision…") and the loop RE-OPENED it, driving a turn that set out
to pin a vision model — while the configured model is ALREADY `vision: true` in the
local provider catalogue. Pointless work the operator stopped by hand.

Contract (2026-12-30 convergence rule, EXTENDED to session nature + item merit):
  G1 a probe / live-test session is NEVER reopened — its rests close as OBSOLETE
     (reason `probe_session`, `closed: obsolete`, each item recorded as discarded);
  G2 an item that asks for a capability the catalogue ALREADY provides is MOOT —
     dropped with a recorded reason and NEVER executed;
  G3 an item that does NOT name a present capability stays OPEN (no over-drop);
  G4 a plain "capability is BROKEN" report is NOT mooted (only a configuration
     request is — the merit probe is bounded).
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-g-")
os.environ["LONGRUN_DATA_DIR"] = TMP

checks = []


def check(name, passed, detail=""):
    checks.append(bool(passed))
    print(("PASS " if passed else "FAIL ") + name
          + ((" :: " + str(detail)) if (detail and not passed) else ""))


from longrun.plan import remains_loop as RL  # noqa: E402

CFG = {"enabled": True, "max_rounds": 3, "remains_loop": True, "remains_max_rounds": 3}
BLOCK = ("worked on it.\n\n**REMAINS**\n- pin a vision model in routing.yaml so screenshots are read\n")

# G1: the probe mark is recognised on the NAME or the FIRST message, and a probe
# session is closed as OBSOLETE — never reopened.
check("G1a is_probe_session sees the mark in the NAME",
      RL.is_probe_session("OBSPROBE", None) is True, None)
check("G1b is_probe_session sees the mark in the FIRST message",
      RL.is_probe_session(None, "livetest: exercise the harness") is True, None)
check("G1c a normal session is NOT a probe",
      RL.is_probe_session("Docs Updater", "please fix the gate") is False, None)
_d = RL.decide("s-probe", BLOCK, cfg=CFG, probe=True)
check("G1d a probe session is NEVER reopened (no continue, closed obsolete)",
      _d.get("continue") is False and _d.get("reason") == "probe_session"
      and _d.get("closed") == "obsolete", _d)
check("G1e its items are DISCARDED with a recorded reason",
      bool(_d.get("resolved")) and all(it.get("why") == ["probe_session"]
                                       for it in _d["resolved"]), _d.get("resolved"))

# G2: a rest asking for a capability the catalogue already provides is MOOT.
_moot = RL.decide("s-moot", BLOCK, cfg=CFG,
                  capability=lambda c: ("moot_capability_present:vision"
                                        if "vision" in c else None))
check("G2 a MOOT capability rest is discarded, not executed",
      _moot.get("continue") is False and _moot.get("reason") == "remains_resolved"
      and any("moot_capability_present:vision" in (it.get("why") or [])
              for it in (_moot.get("resolved") or [])), _moot)

# G3: a rest whose capability is NOT present stays OPEN (the loop does its job).
_live = RL.decide("s-live", BLOCK, cfg=CFG, capability=lambda c: None)
check("G3 a genuinely open item still reopens the loop",
      _live.get("continue") is True and _live.get("reason") == "remains_open", _live)

# G4: the DEFAULT merit probe is bounded — a configuration request for vision is
# moot WHEN the local catalogue already has a vision model; a plain bug report is
# never mooted.
_has_vision = bool(RL._catalog_vision_refs())
_mreq = RL.capability_moot("Pin a vision model in routing.yaml so screenshots are read")
check("G4a a vision CONFIG request is moot when the catalogue has a vision model",
      (_mreq is not None) == _has_vision, (_mreq, _has_vision))
check("G4b a plain 'vision is broken' report is NEVER mooted",
      RL.capability_moot("vision captioning is broken on screenshots") is None,
      RL.capability_moot("vision captioning is broken on screenshots"))

print("---")
print("%d/%d PASS" % (sum(checks), len(checks)))
sys.exit(0 if all(checks) else 1)
