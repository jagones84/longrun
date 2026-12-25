#!/usr/bin/env python3
"""daf110a11a0e — the AHE prediction gate is MANDATORY on the automated self-edit paths

WHY: `harness_evolution.admit()` always required a falsifiable prediction, but
nothing on the REAL admission paths did — the evolve optimizer's proposals and
the autodebug janitor's fixes were gated only by pins, so a self-edit could
land on its author's word alone (Agentic Harness Engineering, arXiv:2604.25850:
the loop must bind every edit to a prediction verified against later records).
This pin locks the gate where the harness actually admits changes:

  A) a proposal WITHOUT a prediction is refused at approval on the optimizer
     path (`improve.decide`), and a janitor fix closed after the gate day
     without one is flagged by the register read and fails `forge.py
     autodebug --strict`; legacy records (pre-gate closes, unstamped
     proposals) are grandfathered;
  B) a proposal WITH a prediction is approved, and once a later record
     exists, `verify_predictions` writes the verdict (verified / refuted)
     back onto the record;
  C) a SKILL delta flows through the optimizer's admission into the same
     inbox, and a PROMPT delta is applied by exact anchor on approval
     (against a scratch prompt file — the live policy text is never touched);
  D) candidate ordering is fixed: registry > skill > prompt.

Deterministic: temp data home, stubbed paths, no model, no server, no network.
Run: python3 tests/acceptance/daf110a11a0e_prediction_gate_mandatory_optimizer_janitor_self_edits_skill_prompt_ordering.py
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-daf110-")
HOME = os.path.join(TMP, "home")
os.makedirs(HOME, exist_ok=True)
os.environ["LONGRUN_DATA_HOME"] = HOME
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_OPTIMIZER_LOG"] = os.path.join(TMP, "optimizer_runs.jsonl")
os.makedirs(os.environ["LONGRUN_RUNS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.evolve import optimizer          # noqa: E402
from longrun.harness.checks import autodebug_register as R  # noqa: E402
from longrun.tools import registry            # noqa: E402
from longrun.util import improve              # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (((" :: " + str(detail)) if detail and not ok else "")))


def free_pattern(tag):
    """An auto_approve pattern that is NOT live, so the applier cannot drop it."""
    live = (registry.tool_spec("shell.exec") or {}).get("auto_approve") or []
    pat = "^%s(\\s|$)" % tag
    n = 0
    while pat in live:
        n += 1
        pat = "^%s-%d(\\s|$)" % (tag, n)
    return pat


PRED = {"fixes": ["probe-friction"], "risks": ["shell-exec-regression"]}

# =========================================================================
# A1 — the optimizer path: no prediction, no approval
# =========================================================================
p_nopred = improve.propose(
    "registry", "delta without prediction", reason="t", origin="optimizer",
    delta={"target": "shell.exec", "field": "auto_approve",
           "add": [free_pattern("gate-nopred")], "reason": "x"})
check("A1 the optimizer record is stamped with the gate",
      p_nopred.get("prediction_gate") is True, p_nopred.get("prediction_gate"))
d = improve.decide(p_nopred["id"], "approve")
check("A2 approval is refused without a prediction",
      d.get("ok") is False and "falsifiable prediction" in str(d.get("error", "")), d)
check("A3 the refused record stays pending (deniable, not landed)",
      (improve.get_proposal(p_nopred["id"]) or {}).get("status") == "pending")

# Grandfathering: an UNSTAMPED record (the pre-gate shape, here an agent-origin
# proposal) is not the gate's business and still approves.
p_legacy = improve.propose(
    "registry", "unstamped record", reason="t", origin="agent",
    delta={"target": "shell.exec", "field": "auto_approve",
           "add": [free_pattern("gate-legacy")], "reason": "x"})
check("A4 an unstamped record carries no gate stamp",
      "prediction_gate" not in p_legacy)
d = improve.decide(p_legacy["id"], "approve")
check("A5 the unstamped record still approves (grandfathered)",
      d.get("ok") is True, d)

# =========================================================================
# A2 — the janitor path: the register read + the round's own strict gate
# =========================================================================
REG = os.path.join(TMP, "register")
os.makedirs(REG, exist_ok=True)


def entry(fname, *, status="open", found="2026-12-25 09:00", pin=None,
          pred_fixes=None, pred_risks=None, repeat_of=None):
    base = fname[:-3]
    for suffix in ("--FIXED-", "--OBSOLETE-"):
        if suffix in base:
            base = base.split(suffix, 1)[0]
    fm = ["---", "id: " + base, "found_at: " + found, "last_seen: " + found,
          "session: s1 (test)", "task_context: test", "category: tool",
          "severity: medium", "status: " + status, "occurrences: 1"]
    if repeat_of:
        fm.append("repeat_of: " + repeat_of)
    if pred_fixes:
        fm.append("prediction_fixes: " + pred_fixes)
    if pred_risks:
        fm.append("prediction_risks: " + pred_risks)
    lines = fm + ["---", "# a problem", "## Symptom", "a problem",
                  "## Suspected cause", "the wrapper never validates its argument"]
    if pin:
        lines.append("pin: " + pin)
    with open(os.path.join(REG, fname), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# closed BEFORE the gate day, no prediction: grandfathered
entry("20261224-0900-s1-legacy--FIXED-20261224.md", status="fixed",
      found="2026-12-24 09:00", pin="tests/acceptance/x.py")
# closed AFTER the gate day, pin but NO prediction: the gate's target
entry("20261225-0900-s1-nopred--FIXED-20261226.md", status="fixed",
      pin="tests/acceptance/x.py")
# closed after the gate day WITH a prediction that later rounds verify
entry("20261225-1000-s1-verified--FIXED-20261226.md", status="fixed",
      pin="tests/acceptance/x.py",
      pred_fixes="20261225-1000-s1-verified")
# closed after the gate day WITH a prediction the register then refutes
entry("20261225-1100-s1-refuted--FIXED-20261226.md", status="fixed",
      pin="tests/acceptance/x.py",
      pred_fixes="20261225-1100-s1-refuted")
# the refuted problem comes back the next round (a declared repeat)
entry("20261227-0900-s1-repeat.md", status="open", found="2026-12-27 09:00",
      repeat_of="20261225-1100-s1-refuted")
# closed on the LAST day with a prediction: no later round yet -> pending
entry("20261227-0800-s1-pending--FIXED-20261227.md", status="fixed",
      found="2026-12-27 08:00", pin="tests/acceptance/x.py",
      pred_fixes="20261227-0800-s1-pending")

rep = R.report(R.scan(REG)["entries"])
check("A6 exactly the post-gate prediction-less fix is unpredicted",
      rep["counts"]["unpredicted"] == 1, rep["counts"])
check("A7 the finding names the unpredicted fix",
      any(f.get("kind") == "unpredicted-fix"
          and "20261225-0900-s1-nopred" in (f.get("ids") or [])
          for f in rep["findings"]), rep["findings"])
outcomes = {o["id"]: o["outcome"] for o in rep["predictions"]}
check("A8 a later quiet round verifies the prediction",
      outcomes.get("20261225-1000-s1-verified") == "verified", outcomes)
check("A9 a repeat after the fix refutes the prediction",
      outcomes.get("20261225-1100-s1-refuted") == "refuted", outcomes)
check("A10 no later round leaves the outcome pending",
      outcomes.get("20261227-0800-s1-pending") == "pending", outcomes)


def forge_strict(regdir):
    home = os.path.join(TMP, "fh-" + os.path.basename(regdir))
    os.makedirs(os.path.join(home, "autodebug"), exist_ok=True)
    for fn in os.listdir(regdir):
        with open(os.path.join(regdir, fn), encoding="utf-8") as f:
            body = f.read()
        with open(os.path.join(home, "autodebug", fn), "w", encoding="utf-8") as f:
            f.write(body)
    env = dict(os.environ)
    env["LONGRUN_DATA_HOME"] = home
    return subprocess.run([sys.executable, os.path.join(REPO, "forge.py"),
                           "autodebug", "--strict"],
                          cwd=TMP, env=env, capture_output=True, text=True,
                          timeout=180)


bad = forge_strict(REG)
check("A11 --strict exits 1 on a register with an unpredicted post-gate fix",
      bad.returncode == 1, bad.returncode)
REG_OK = os.path.join(TMP, "register-ok")
os.makedirs(REG_OK, exist_ok=True)
for fn in os.listdir(REG):
    if "nopred" in fn:
        continue
    with open(os.path.join(REG, fn), encoding="utf-8") as f:
        body = f.read()
    with open(os.path.join(REG_OK, fn), "w", encoding="utf-8") as f:
        f.write(body)
good = forge_strict(REG_OK)
check("A12 --strict exits 0 when every post-gate fix carries a prediction",
      good.returncode == 0, (good.returncode, good.stderr[-300:]))

# =========================================================================
# B — with a prediction: approved, then verified against the NEXT records
# =========================================================================
p_pred = improve.propose(
    "registry", "delta with prediction", reason="t", origin="optimizer",
    delta={"target": "shell.exec", "field": "auto_approve",
           "add": [free_pattern("gate-pred")], "reason": "x"},
    experiment={"failure_mode": "probe-friction", "prediction": PRED})
d = improve.decide(p_pred["id"], "approve")
check("B1 approval lands with a prediction", d.get("ok") is True, d)
rec = improve.get_proposal(p_pred["id"]) or {}
check("B2 the landed record awaits verification",
      rec.get("prediction_status") == "awaiting-verification",
      rec.get("prediction_status"))
rows = improve.verify_predictions()
check("B3 no later record yet: nothing is verified on zero observation",
      all(r["proposal"] != p_pred["id"] for r in rows), rows)
# The next round's record: the same failure mode evidenced again.
improve.propose(
    "registry", "later evidence", reason="t", origin="agent",
    delta={"target": "shell.exec", "field": "auto_approve",
           "add": [free_pattern("gate-later")], "reason": "x"},
    experiment={"failure_mode": "probe-friction"})
rows = improve.verify_predictions()
mine = [r for r in rows if r["proposal"] == p_pred["id"]]
check("B4 the next round's records verify the prediction (here: refuted)",
      len(mine) == 1 and mine[0]["outcome"] == "refuted", rows)
rec = improve.get_proposal(p_pred["id"]) or {}
check("B5 the verdict is recorded on the proposal record",
      (rec.get("prediction_verification") or {}).get("outcome") == "refuted",
      rec.get("prediction_verification"))

# A prediction whose failure mode never recurs is verified, not refuted.
p_ok = improve.propose(
    "registry", "delta with a holding prediction", reason="t", origin="optimizer",
    delta={"target": "shell.exec", "field": "auto_approve",
           "add": [free_pattern("gate-holds")], "reason": "x"},
    experiment={"failure_mode": "other-mode",
                "prediction": {"fixes": ["other-mode"], "risks": []}})
improve.decide(p_ok["id"], "approve")
improve.propose(
    "registry", "later unrelated evidence", reason="t", origin="agent",
    delta={"target": "shell.exec", "field": "auto_approve",
           "add": [free_pattern("gate-unrelated")], "reason": "x"},
    experiment={"failure_mode": "probe-friction"})
rows = improve.verify_predictions()
mine = [r for r in rows if r["proposal"] == p_ok["id"]]
check("B6 a failure mode that stays gone verifies the prediction",
      len(mine) == 1 and mine[0]["outcome"] == "verified", rows)

# =========================================================================
# C — skill and prompt deltas through the same admission
# =========================================================================
skill_delta = {"kind": "skill", "category": "core", "name": "gate-probe-skill",
               "content": "---\nname: gate-probe-skill\n"
                          "description: probe skill for the prediction gate pin\n"
                          "---\n# Probe\nbody\n",
               "reason": "probe", "prediction": PRED}
pid = optimizer._submit(skill_delta, {"failure_mode": "probe-friction"}, "s-gate")
rec = improve.get_proposal(pid) if pid else None
check("C1 a skill delta is admitted as a skill proposal", bool(rec)
      and rec.get("scope") == "skill", pid)
check("C2 the skill proposal is gated and carries the prediction",
      bool(rec) and rec.get("prediction_gate") is True
      and (rec.get("experiment") or {}).get("prediction") == PRED, rec)
draft = (rec or {}).get("target_path") or ""
check("C3 the draft folder holds the exact SKILL.md bytes",
      bool(draft) and os.path.isfile(os.path.join(draft, "SKILL.md"))
      and open(os.path.join(draft, "SKILL.md"), encoding="utf-8").read()
      == skill_delta["content"], draft)

# Prompt apply, against a SCRATCH prompt file (the live text is never touched).
scratch = os.path.join(TMP, "prompts.py")
body = 'POLICY = (\n    "- **Anchor rule.** do the thing.\\n"\n)\n'
with open(scratch, "w", encoding="utf-8") as f:
    f.write(body)
improve.PROMPT_PATH = scratch
p_prompt = improve.propose(
    "prompt", "prompt delta", reason="t", origin="optimizer",
    delta={"kind": "prompt", "anchor": "do the thing.",
           "replacement": "do the thing, verified.",
           "base_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()},
    experiment={"prediction": PRED})
d = improve.decide(p_prompt["id"], "approve")
check("C4 a prompt delta with a prediction approves", d.get("ok") is True, d)
check("C5 approval writes exactly the anchored replacement",
      open(scratch, encoding="utf-8").read()
      == body.replace("do the thing.", "do the thing, verified."))
p_prompt2 = improve.propose(
    "prompt", "prompt delta without prediction", reason="t", origin="optimizer",
    delta={"kind": "prompt", "anchor": "verified.", "replacement": "changed."})
d = improve.decide(p_prompt2["id"], "approve")
check("C6 a prompt delta without a prediction is refused at the same gate",
      d.get("ok") is False and "falsifiable prediction" in str(d.get("error", "")), d)

# =========================================================================
# D — the fixed candidate ordering: registry > skill > prompt
# =========================================================================
reg_d = {"target": "shell.exec", "field": "approval", "value": "auto"}
check("D1 registry beats skill and prompt",
      optimizer.select_delta([skill_delta, reg_d,
                              {"kind": "prompt", "anchor": "a",
                               "replacement": "b"}]) is reg_d)
check("D2 skill beats prompt",
      optimizer.select_delta([{"kind": "prompt", "anchor": "a",
                               "replacement": "b"}, skill_delta]) is skill_delta)
check("D3 a lone prompt delta is still selectable (last, not banned)",
      optimizer.select_delta([{"kind": "prompt", "anchor": "a",
                               "replacement": "b"}]) is not None)
check("D4 an unmarked delta is a registry delta",
      optimizer.delta_kind({}) == "registry")

print("---")
ok_n = sum(RESULTS)
print("daf110a11a0e: %d/%d PASS" % (ok_n, len(RESULTS)))
raise SystemExit(0 if ok_n == len(RESULTS) else 1)
