#!/usr/bin/env python3
"""eval_producer — produce OBSERVED scores for the golden-answer eval set.

The gap this closes: `golden_answers.evaluate(doc, answers=None)` already
accepted live per-case answers, and the forge CLI now exposes them via
`golden-answers evaluate --answers FILE.json`, but nothing ever PRODUCED
live answers, so `eval/baseline.json` stayed a placeholder floor with no
observed report (and no trace_id) ever compared against it.

What this script does, per run:
  1. loads `eval/golden_answers.json` (repo, tracked input);
  2. for each case, calls the `chat` role model ONCE through longrun's own
     routing (`routing.role_model("chat")` + `server.stream_with_fallback`,
     the same dispatch the WebUI uses) — max one call per case, one attempt,
     no retries beyond the dispatcher's own configured fallback chain;
  3. scores the collected answers with the REAL `golden_answers.evaluate()`;
  4. writes a report {format: "longrun-eval-observed/1", date, model,
     arm, scores, per_case, trace_id} to the DATA home
     (`<DATA_DIR>/eval/observed-<date>.json`) — never into the repo;
  5. prints the `evals_baseline.compare` verdict against a REDUCED baseline
     built in memory from `eval/baseline.json`, filtered to the dimensions
     this producer actually measures (correctness, groundedness). The repo
     baseline file is NOT modified.

ARM DECLARATION: this is an ANSWER eval arm, not an agent eval. The model
receives ONLY the case's question + source material as a single user
message — no agent system prompt, no tools, no loop. Scores therefore say
how the chat-role model answers grounded questions, not how the agent
behaves end to end.

The model caller is dependency-injectable (`caller(prompt, case) ->
{"answer", "model", "usage"}`) so the acceptance pin can run the whole
pipeline with a fake caller and no network.

Run: python3 scripts/eval_producer.py [--out-dir DIR] [--golden FILE]
     [--baseline FILE]
Exit code: the baseline compare exit (0 pass / 1 regression / 2 config).
"""
import argparse
import json
import os
import sys
import uuid
from datetime import date

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.harness.checks import evals_baseline, golden_answers  # noqa: E402
from longrun.util import paths  # noqa: E402

FORMAT = "longrun-eval-observed/1"
ARM = "chat-role question+source"
MEASURED = ("correctness", "groundedness")
ROLE = "chat"


def _source_text(case):
    """Flatten a case's source (str | list[str|dict]) to plain text."""
    source = case.get("source")
    if isinstance(source, str):
        return source
    parts = []
    for item in source or ():
        if isinstance(item, dict):
            parts.append(str(item.get("content") or ""))
        else:
            parts.append(str(item))
    return "\n".join(p for p in parts if p)


def build_prompt(case):
    """The whole eval input: question + source, nothing else (see ARM)."""
    return ("Answer the question using only the source material below.\n\n"
            "Question: %s\n\nSource:\n%s" % (case["question"], _source_text(case)))


def make_live_caller(session_id):
    """The real caller: chat-role model via longrun's own routing/dispatch.

    One call per case; usage is priced into the cost ledger under
    `session_id` so the run's spend is visible in the Cost panel.
    """
    from longrun.core.server import stream_with_fallback
    from longrun.model import costs, routing

    def caller(prompt, case):
        model = routing.role_model(ROLE)
        usage = {}
        answer, _think, used = stream_with_fallback(
            [{"role": "user", "content": prompt}], model, ROLE,
            lambda ch, t: None, timeout=300, usage=usage)
        used = used or model
        try:
            costs.record(session_id, used, usage, tag="eval-producer", role=ROLE)
        except Exception:  # noqa: BLE001 — accounting never breaks the eval
            pass
        return {"answer": answer or "", "model": used, "usage": usage}

    return caller


def produce(doc, caller):
    """Call `caller` once per case; return ({id: answer}, [call records])."""
    loaded = golden_answers.load_golden(doc)
    if not loaded.get("ok"):
        raise ValueError(loaded.get("reason"))
    answers, calls = {}, []
    for case in loaded["cases"]:
        got = caller(build_prompt(case), case) or {}
        answers[case["id"]] = got.get("answer") or ""
        calls.append({"id": case["id"], "model": got.get("model"),
                      "usage": got.get("usage") or {}})
    return answers, calls


def reduced_baseline(baseline_doc, measured=MEASURED):
    """The repo baseline filtered to the dimensions actually measured."""
    scores = (baseline_doc or {}).get("scores") or {}
    return {"scores": {k: scores[k] for k in measured if k in scores}}


def build_report(doc, caller, baseline_doc, when=None):
    """Run the eval and build the observed report + baseline verdict."""
    answers, calls = produce(doc, caller)
    scored = golden_answers.evaluate(doc, answers=answers)
    per_case = scored.get("cases") or []
    total = scored.get("total") or 0
    passed = scored.get("passed") or 0
    groundedness = (round(sum((c.get("score") or 0.0) for c in per_case)
                          / total * 100, 2) if total else 0.0)
    scores = {"correctness": round(passed / total * 100, 2) if total else 0.0,
              "groundedness": groundedness}
    models = sorted({c["model"] for c in calls if c.get("model")})
    report = {
        "format": FORMAT,
        "date": (when or date.today()).isoformat(),
        "model": models[0] if len(models) == 1 else (models or None),
        "arm": ARM,
        "scores": scores,
        "per_case": [{"id": c["id"], "passed": c["passed"],
                      "score": c.get("score"), "grounded": c.get("grounded"),
                      "expected_supported": c.get("expected_supported"),
                      "expected_total": c.get("expected_total")}
                     for c in per_case],
        "trace_id": str(uuid.uuid4()),
        "calls": calls,
    }
    verdict = evals_baseline.compare(reduced_baseline(baseline_doc), report)
    return report, verdict


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--golden", default=os.path.join(REPO, "eval", "golden_answers.json"))
    ap.add_argument("--baseline", default=os.path.join(REPO, "eval", "baseline.json"))
    ap.add_argument("--out-dir", default=os.path.join(paths.DATA_DIR, "eval"))
    args = ap.parse_args(argv)
    with open(args.golden, encoding="utf-8") as fh:
        doc = json.load(fh)
    with open(args.baseline, encoding="utf-8") as fh:
        baseline_doc = json.load(fh)
    today = date.today()
    session_id = "eval-producer-%s" % today.isoformat()
    report, verdict = build_report(doc, make_live_caller(session_id), baseline_doc, when=today)
    os.makedirs(args.out_dir, exist_ok=True)
    out_path = os.path.join(args.out_dir, "observed-%s.json" % today.isoformat())
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)
    print(json.dumps({"report": out_path, "scores": report["scores"],
                      "model": report["model"], "trace_id": report["trace_id"],
                      "baseline_verdict": verdict}, indent=2, ensure_ascii=False))
    return verdict.get("exit", 2)


if __name__ == "__main__":
    sys.exit(main())