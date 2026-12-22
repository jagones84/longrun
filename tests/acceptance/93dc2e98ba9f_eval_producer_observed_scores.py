#!/usr/bin/env python3
"""93dc2e98ba9f — eval producer: observed scores from live answers, fake-caller pinned

WHY: golden_answers.evaluate() accepted live per-case answers and the forge
CLI gained `--answers`, but nothing PRODUCED live answers: no observed
report was ever written and eval/baseline.json was never compared against
real model output. scripts/eval_producer.py is that producer.

Contract (all offline — a FAKE caller is injected, no network, no model):
  A) the producer module loads and exposes the DI seam (build_report /
     produce / reduced_baseline / make_live_caller);
  B) with a fake caller returning the reference answer for every case but
     one (left empty), build_report yields the observed report shape:
     format longrun-eval-observed/1, date, model, the declared ANSWER-eval
     arm, a uuid trace_id, one per_case row per golden case;
  C) scores come from the REAL golden_answers.evaluate(): correctness is
     the passed fraction (< 100 because of the empty case) and
     groundedness the mean per-case score x100, both recomputed here
     independently and compared;
  D) the baseline is REDUCED in memory to the measured dimensions only
     (correctness, groundedness) — the repo baseline file keeps all five;
  E) evals_baseline.compare on the reduced baseline returns a coherent
     exit (0 pass / 1 regression) and carries the report's trace_id; a
     synthetic zero report regresses (exit 1);
  F) the forge CLI wiring: `golden-answers evaluate --answers FILE.json`
     with all-empty answers exits 1 (fail), while the default run with no
     --answers still exits 0 (reference answers, behaviour unchanged).

Run: python3 tests/acceptance/93dc2e98ba9f_eval_producer_observed_scores.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import uuid

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


try:
    from longrun.harness.checks import evals_baseline as EB
    from longrun.harness.checks import golden_answers as GA
except Exception as exc:
    check("A0 harness checks importable", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

spec = importlib.util.spec_from_file_location(
    "eval_producer", os.path.join(REPO, "scripts", "eval_producer.py"))
EP = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(EP)
except Exception as exc:
    check("A1 eval_producer importable", False, exc)
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(1)

check("A1 eval_producer importable + DI seam exposed",
      all(callable(getattr(EP, n, None)) for n in
          ("build_report", "produce", "reduced_baseline", "make_live_caller", "build_prompt")))
check("A2 FORMAT + arm declared",
      EP.FORMAT == "longrun-eval-observed/1" and "question+source" in EP.ARM, EP.ARM)

with open(os.path.join(REPO, "eval", "golden_answers.json"), encoding="utf-8") as fh:
    doc = json.load(fh)
with open(os.path.join(REPO, "eval", "baseline.json"), encoding="utf-8") as fh:
    baseline_doc = json.load(fh)
loaded = GA.load_golden(doc)
cases = loaded["cases"]
empty_id = cases[0]["id"]
expected_answers = {c["id"]: ("" if c["id"] == empty_id else c["reference_answer"])
                    for c in cases}


def fake_caller(prompt, case):
    return {"answer": expected_answers[case["id"]], "model": "fake:model",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


report, verdict = EP.build_report(doc, fake_caller, baseline_doc)

check("B1 report shape",
      report.get("format") == "longrun-eval-observed/1"
      and bool(report.get("date")) and report.get("model") == "fake:model"
      and report.get("arm") == EP.ARM, report.get("format"))
try:
    uuid.UUID(str(report.get("trace_id")))
    trace_ok = True
except (ValueError, TypeError):
    trace_ok = False
check("B2 trace_id is a uuid", trace_ok, report.get("trace_id"))
check("B3 one per_case row per golden case, empty case failed",
      len(report.get("per_case") or []) == len(cases)
      and [r for r in report["per_case"] if r["id"] == empty_id][0]["passed"] is False
      and all(r["passed"] for r in report["per_case"] if r["id"] != empty_id))

real = GA.evaluate(doc, answers=expected_answers)
exp_correctness = round(real["passed"] / real["total"] * 100, 2)
exp_groundedness = round(sum((c.get("score") or 0.0) for c in real["cases"])
                         / real["total"] * 100, 2)
check("C1 correctness from real evaluate(), < 100 with one empty answer",
      report["scores"]["correctness"] == exp_correctness and exp_correctness < 100,
      report["scores"])
check("C2 groundedness = mean per-case score x100 from real evaluate()",
      report["scores"]["groundedness"] == exp_groundedness, report["scores"])

reduced = EP.reduced_baseline(baseline_doc)
check("D1 reduced baseline carries only the measured dimensions",
      set((reduced.get("scores") or {}).keys()) == {"correctness", "groundedness"}
      and set((baseline_doc.get("scores") or {}).keys()) == set(EB.DIMENSIONS),
      reduced)

check("E1 compare exit coherent with its regressions + trace_id carried",
      verdict.get("exit") == (1 if verdict.get("regressions") else 0)
      and verdict.get("trace_id") == report.get("trace_id"), verdict)
zero = dict(report, scores={"correctness": 0.0, "groundedness": 0.0})
check("E2 a zero report regresses against the reduced baseline (exit 1)",
      EB.compare(reduced, zero).get("exit") == 1)

with tempfile.TemporaryDirectory() as td:
    answers_path = os.path.join(td, "answers.json")
    with open(answers_path, "w", encoding="utf-8") as fh:
        json.dump({c["id"]: "" for c in cases}, fh)
    golden_path = os.path.join(REPO, "eval", "golden_answers.json")
    forge = os.path.join(REPO, "forge.py")
    r_bad = subprocess.run([sys.executable, forge, "golden-answers", "evaluate",
                            golden_path, "--answers", answers_path],
                           capture_output=True, text=True, timeout=120)
    r_def = subprocess.run([sys.executable, forge, "golden-answers", "evaluate", golden_path],
                           capture_output=True, text=True, timeout=120)
check("F1 forge --answers with all-empty answers exits 1 (fail)",
      r_bad.returncode == 1 and json.loads(r_bad.stdout).get("verdict") == "fail",
      (r_bad.returncode, r_bad.stdout[:200], r_bad.stderr[:200]))
check("F2 forge default (no --answers) unchanged: exits 0 (pass)",
      r_def.returncode == 0 and json.loads(r_def.stdout).get("verdict") == "pass",
      (r_def.returncode, r_def.stdout[:200], r_def.stderr[:200]))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)