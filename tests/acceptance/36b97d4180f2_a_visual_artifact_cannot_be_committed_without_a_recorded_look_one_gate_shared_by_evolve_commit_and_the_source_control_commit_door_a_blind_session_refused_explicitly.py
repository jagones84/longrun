#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a visual artifact needs a LOOK before it can be committed.) — pins wording/structure/call-shape in core, harness, src/longrun/core; drift reddens it with the behaviour intact
"""36b97d4180f2 — a visual artifact needs a LOOK before it can be committed.

2027-01-01 (operator mandate, Case 2). The operator's session A44 confessed:
*"I committed three re-rendered pages without ever looking at the result, and my
only proof was a schema gate."* A schema/structural gate is a PROXY; the outcome
is "was the render looked at". The existing `incomplete_verification` autodebug
category recorded that failure AFTER the fact — nothing prevented it.

The contract pinned here:
  * `visual_gate` classifies HTML/SVG/rendered images as VISUAL, and JS/CSS as code;
  * a commit is REFUSED, with a reason naming the artifacts, until an evidence row
    INSIDE the window covers them AND names the viewer that looked;
  * an evidence row that names no viewer is a record that nobody watched;
  * BOTH commit doors (`evolve.commit`, the source-control `commit`) call the ONE
    shared entry point;
  * the verifier CLI refuses loudly when no vision model is configured — a blind
    session must never "verify" a render.

Deterministic: no model, server, network or browser. The evidence store lives in a
temp dir.
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (("  :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.harness import visual_gate as VG  # noqa: E402

HTML = "docs/diagrams/longrun-architecture.html"
SVG = "docs/diagrams/architecture.svg"
JS = "webui/assets/app/15-feed.js"

# ----------------------------------------------------------------- A: what is visual ----
check("A1 an HTML page and an SVG are visual artifacts",
      set(VG.visual_artifacts([HTML, SVG])) == {HTML, SVG})
check("A2 code is NOT visual (the battery already pins it)",
      VG.visual_artifacts([JS, "src/longrun/agent/agent.py", "README.md"]) == [])
check("A3 a rendered screenshot counts as visual",
      VG.visual_artifacts(["x.png", "y.JPG"]) == ["x.png", "y.JPG"])

# ------------------------------------------------------------- B: the gate refuses ----
now = time.time()
with tempfile.TemporaryDirectory() as tmp:
    ok, why, art = VG.gate([HTML, JS], data_dir=tmp, now=now)
    check("B1 a visual artifact with no recorded look is REFUSED",
          ok is False and art == [HTML])
    check("B2 the refusal NAMES the artifact and says how to satisfy the gate",
          HTML.split("/")[-1] in why and "visual_verify" in why and "BLOCKED" in why)

    VG.record([HTML], viewer="openrouter:google/gemini-3.8-flash",
              note="high-level page renders, block lists readable",
              image="/tmp/render.png", data_dir=tmp, ts=now - 5)
    ok2, why2, _ = VG.gate([HTML], data_dir=tmp, now=now)
    check("B3 a recorded look COVERS the artifact and the gate opens",
          ok2 is True and "gemini" in why2)

    VG.record([HTML], viewer="", note="nobody looked", data_dir=tmp, ts=now)
    ok3, why3, _ = VG.gate([SVG], data_dir=tmp, now=now)
    check("B4 a row that names NO viewer is not evidence (a different artifact too)",
          ok3 is False)

    VG.record([SVG], viewer="", note="blind", data_dir=tmp, ts=now)
    ok4, why4, _ = VG.gate([SVG], data_dir=tmp, now=now)
    check("B5 a viewer-less row covering the artifact is still REFUSED, with why",
          ok4 is False and "NO viewer" in why4)

    VG.record([SVG], viewer="openrouter:google/gemini-3.8-flash",
              data_dir=tmp, ts=now - 10 * 3600)
    ok5, _, _ = VG.gate([SVG], data_dir=tmp, now=now)
    check("B6 evidence OUTSIDE the window does not cover (a stale look is not a look)",
          ok5 is False)

    VG.record([SVG], viewer="openrouter:google/gemini-3.8-flash",
              data_dir=tmp, ts=now)
    ok6, why6, _ = VG.gate([SVG], data_dir=tmp, now=now)
    check("B7 a fresh look by a named viewer opens the gate", ok6 is True)

    ok7, why7, _ = VG.gate(["src/longrun/agent/agent.py"], data_dir=tmp, now=now)
    check("B8 a code-only change never needs visual evidence",
          ok7 is True and "no visual artifact" in why7)

# ------------------------------------------------------- C: one home, both doors ----
EVO = _read("src", "longrun", "core", "evolution.py")
REPO_GIT = _read("src", "longrun", "core", "repogit.py")
check("C1 evolve.commit consults the shared gate before staging",
      "visual_gate as _vg" in EVO and "_vg.gate(_changed)" in EVO)
check("C2 the source-control commit door consults the SAME entry point",
      "visual_gate as _vg" in REPO_GIT and "_vg.gate(_names)" in REPO_GIT)
check("C3 the rule has ONE home (the two doors hold no second copy of the list)",
      '".html"' in _read("src", "longrun", "harness", "visual_gate.py")
      and '".html"' not in EVO and '".html"' not in REPO_GIT)

# ------------------------------------------------------------- D: the verifier CLI ----
from longrun.harness.execution import visual_verify as VV  # noqa: E402

_orig = VV._vision_ref
try:
    VV._vision_ref = lambda: ""
    row, err = VV.run([HTML], image="/tmp/render.png", data_dir="/tmp")
    check("D1 a blind session with no vision model is REFUSED explicitly",
          row is None and "no vision model is configured" in (err or ""))
    VV._vision_ref = lambda: "openrouter:google/gemini-3.8-flash"
    row2, err2 = VV.run([HTML], image="", data_dir="/tmp")
    check("D2 a look with no rendered image is REFUSED (nothing was looked at)",
          row2 is None and "--image" in (err2 or ""))
    row3, err3 = VV.run([], image="/tmp/x.png", data_dir="/tmp")
    check("D3 no artifact named is REFUSED", row3 is None and "no artifact" in (err3 or ""))
    check("D4 the refusal NAMES the operator alternative (else the gate is a dead end)",
          "--viewer" in (err or ""))
finally:
    VV._vision_ref = _orig

# The mandate allows the evidence to come from a vision model OR FROM THE OPERATOR.
# Without the operator path the gate is unsatisfiable in a DEFAULT config (no
# `image_caption_model`, no `vision` role) — a page could never be committed again.
with tempfile.TemporaryDirectory() as tmp:
    VV._vision_ref = lambda: ""
    try:
        rowop, errop = VV.run([HTML], image="", data_dir=tmp,
                              viewer="operator:jagones84")
    finally:
        VV._vision_ref = _orig
    check("D5 a NAMED operator look records the evidence with no vision model",
          rowop is not None and errop is None and rowop.get("viewer") == "operator:jagones84")
    okop, whyop, _ = VG.gate([HTML], data_dir=tmp, now=time.time())
    check("D6 an operator look OPENS the gate (the commit can proceed)",
          okop is True and "operator" in whyop)
    _, errbad = VV.run([HTML], image="", data_dir=tmp, viewer="   ")
    # Janitor 20270101: with a `vision` role now pinned in config/routing.yaml
    # the blank viewer falls through to the model path, which refuses for a
    # missing --image instead of 'no vision model'. Either way a blank viewer
    # is NOT anonymous evidence — the refusal is the invariant.
    check("D7 a blank viewer is NOT anonymous evidence (it falls through and refuses)",
          errbad is not None and ("no vision model" in (errbad or "") or "--image" in (errbad or "")))

# --------------------------------------------- E: the machine-generated exception ----
# Measured while landing this gate: scripts/check.sh step 9 rewrites the architecture
# INVENTORY page from the tree on every release — a look on it would block every
# commit forever. Derived files are declared in config/docs.yaml, never here.
DERIVED = "docs/diagrams/longrun-architecture-inventory.html"
check("E1 the machine-generated list is CONFIG (config/docs.yaml doc_review.generated)",
      DERIVED in VG.derived_artifacts())
okd, whyd, artd = VG.gate([DERIVED], data_dir=os.path.join(REPO, ".nosuchstore"))
check("E2 a machine-generated artifact needs NO look (else every commit is blocked)",
      okd is True and "machine-generated" in whyd and artd == [])
okm, whym, artm = VG.gate([DERIVED, HTML], data_dir=os.path.join(REPO, ".nosuchstore"))
check("E3 a hand-authored page BESIDE it still needs the look (no blanket skip)",
      okm is False and artm == [HTML])
check("E4 the skip list is not hardcoded in the gate module",
      '"' + DERIVED + '"' not in _read("src", "longrun", "harness",
                                       "visual_gate.py"))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
