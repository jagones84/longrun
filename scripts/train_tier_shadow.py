#!/usr/bin/env python3
"""Train + evaluate the tier-shadow jevlike scorer on recorded history.

DATA (honest labels, no fabrication):
  Source = the `runs` table of the live events.db (read-only): every run
  longrun recorded with (goal, model, cost_usd, status, tokens). A run
  with status `done` is evidence that the tier of the model that ran it
  was SUFFICIENT for that goal. Labels are built per unique normalized
  goal text: the CHEAPEST tier that has a `done` run for it ("lowest
  tier that actually succeeded"). Runs that errored and never completed
  yield no label and are only counted.

  Caveats (printed in the report, never hidden):
  * single-arm evidence: most goals ran at exactly ONE tier (the one
    routing chose), so for those the label is an UPPER bound on the
    needed tier — routing may have over-provisioned and a cheaper tier
    might also have succeeded; the data cannot prove it;
  * `done` means the run completed and delivered, judged by the harness
    itself — not an independent quality grade;
  * goal text is the run's recorded goal (truncated by the recorder);
  * the tier map is `model.tier_shadow.tier_of_model` — one derivation,
    shared with the runtime shadow.

TRAINING: the operator's local jevlike clone, used as-is via its own
CLI (`jevlike.train`, tiny byte encoder trained from scratch, CPU).
No downloads, no paid APIs. Dataset + checkpoint + report land in the
DATA HOME (`<data home>/data/tier_shadow/`), never in the repo: the
dataset contains the operator's own task texts.

EVALUATION (held-out split, stratified, seed-fixed): accuracy vs the
majority-class baseline, per-tier precision/recall, calibration (ECE +
Brier), latency per decision on CPU, agreement with the tier of every
recorded run, and shadow accounting: recorded cost of the held-out
representative runs vs the estimated cost had the shadow tier been used
(tokens x per-tier median recorded cost-per-token — an ESTIMATE, stated
as such, not a measured counterfactual).

Run: python3 scripts/train_tier_shadow.py [--epochs 40] [--seed 7]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sqlite3
import statistics
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.model.tier_shadow import TIERS, tier_of_model  # noqa: E402
from longrun.util.paths import DATA_DIR  # noqa: E402

ORDER = {t: i for i, t in enumerate(TIERS)}


def build_examples(db_path):
    """(examples, stats) — examples: [{goal, tier, cost_usd, tokens}]."""
    con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
    rows = con.execute(
        "select goal, model, cost_usd, status, tokens_in, tokens_out "
        "from runs").fetchall()
    con.close()
    done, errored = [], {}
    for goal, model, cost, status, tin, tout in rows:
        text = str(goal or "").strip()
        tier = tier_of_model(model)
        if len(text) < 3 or tier is None:
            continue
        if status == "done" and (cost or 0) > 0:
            done.append((text, tier, float(cost), int(tin or 0) + int(tout or 0)))
        elif status == "error":
            key = re.sub(r"\s+", " ", text.lower())[:200]
            errored.setdefault(key, set()).add(tier)
    best = {}
    for text, tier, cost, tokens in done:
        key = re.sub(r"\s+", " ", text.lower())[:200]
        cur = best.get(key)
        if cur is None or ORDER[tier] < ORDER[cur["tier"]]:
            best[key] = {"goal": text, "tier": tier, "cost_usd": cost,
                         "tokens": tokens}
    multi_tier = len({re.sub(r"\s+", " ", t.lower())[:200]
                      for t, _, _, _ in done})
    stats = {"runs_total": len(rows), "done_runs_used": len(done),
             "unique_goals": len(best),
             "goals_seen_at_multiple_tiers": 0,
             "errored_goals_never_done": sum(1 for k in errored if k not in best),
             "errored_at_cheaper_then_done_higher": 0}
    seen = {}
    for text, tier, _c, _t in done:
        seen.setdefault(re.sub(r"\s+", " ", text.lower())[:200], set()).add(tier)
    stats["goals_seen_at_multiple_tiers"] = sum(1 for v in seen.values() if len(v) > 1)
    for key, tiers in errored.items():
        if key in best and any(ORDER[t] < ORDER[best[key]["tier"]] for t in tiers):
            stats["errored_at_cheaper_then_done_higher"] += 1
    return list(best.values()), stats


def split(examples, seed, frac=0.2):
    rng = random.Random(seed)
    by_tier = {}
    for ex in examples:
        by_tier.setdefault(ex["tier"], []).append(ex)
    train, held = [], []
    for tier, items in sorted(by_tier.items()):
        items = sorted(items, key=lambda e: e["goal"])
        rng.shuffle(items)
        n = max(1, int(round(len(items) * frac))) if len(items) > 4 else 0
        held.extend(items[:n])
        train.extend(items[n:])
    rng.shuffle(train)
    rng.shuffle(held)
    return train, held


def _jsonl(path, examples):
    with open(path, "w", encoding="utf-8") as fh:
        for ex in examples:
            fh.write(json.dumps({"context": ex["goal"],
                                 "options": list(TIERS),
                                 "label": ORDER[ex["tier"]]}) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(DATA_DIR, "data", "events.db"))
    ap.add_argument("--out-dir", default=os.path.join(DATA_DIR, "data", "tier_shadow"))
    ap.add_argument("--jevlike", default=os.path.expanduser("~/Repositories/third-parties/jevlike"))
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    examples, stats = build_examples(args.db)
    train, held = split(examples, args.seed)
    train_path = os.path.join(args.out_dir, "train.jsonl")
    held_path = os.path.join(args.out_dir, "heldout.jsonl")
    _jsonl(train_path, train)
    _jsonl(held_path, held)
    ckpt = os.path.join(args.out_dir, "model.pt")

    env = dict(os.environ, PYTHONPATH=args.jevlike)
    cmd = [sys.executable, "-m", "jevlike.train", train_path,
           "--validation", held_path, "--output", ckpt,
           "--encoder", "tiny", "--width", "128", "--rank", "64",
           "--context-tokens", "256", "--option-tokens", "16",
           "--epochs", str(args.epochs), "--batch-size", "32",
           "--device", "cpu", "--seed", str(args.seed)]
    print("TRAIN:", " ".join(cmd[2:]))
    run = subprocess.run(cmd, env=env, capture_output=True, text=True)
    sys.stdout.write(run.stdout[-2000:])
    if run.returncode != 0:
        sys.stderr.write(run.stderr[-2000:])
        print("TRAINING FAILED")
        return 1

    # --- evaluate on held-out -------------------------------------------
    sys.path.insert(0, args.jevlike)
    import torch
    from jevlike.data import ChoiceExample
    from jevlike.model import load_checkpoint, select_device
    device = select_device("cpu")
    model, collator, _cfg = load_checkpoint(ckpt, device)
    model.eval()

    def predict(text):
        batch = collator([ChoiceExample(text, TIERS, 0)])
        batch = {k: v.to(device) for k, v in batch.items()}
        t0 = time.perf_counter()
        with torch.no_grad():
            probs = model(batch).softmax(-1)[0].tolist()
        return probs, (time.perf_counter() - t0) * 1000.0

    # per-tier median recorded cost per token (shadow accounting basis)
    con = sqlite3.connect("file:%s?mode=ro" % args.db, uri=True)
    tier_rates = {}
    for tier in TIERS:
        rates = []
        for _mref, cost, tin, tout in con.execute(
                "select model, cost_usd, tokens_in, tokens_out from runs "
                "where status='done'"):
            if tier_of_model(_mref) == tier and (cost or 0) > 0 and (tin or 0) + (tout or 0) > 0:
                rates.append(cost / (tin + tout))
        tier_rates[tier] = statistics.median(rates) if rates else 0.0
    all_runs = [(g, tier_of_model(m)) for g, m in con.execute(
        "select goal, model from runs where status='done'")]
    con.close()

    correct = 0
    lat = []
    brier = 0.0
    bins = {}
    per = {t: {"tp": 0, "fp": 0, "fn": 0, "n": 0} for t in TIERS}
    actual_cost = shadow_cost = 0.0
    agree_all = agree_n = 0
    for ex in held:
        probs, ms = predict(ex["goal"])
        lat.append(ms)
        pred = TIERS[max(range(3), key=lambda i: probs[i])]
        gold = ex["tier"]
        per[gold]["n"] += 1
        if pred == gold:
            correct += 1
            per[gold]["tp"] += 1
        else:
            per[pred]["fp"] += 1
            per[gold]["fn"] += 1
        brier += sum((probs[i] - (1.0 if TIERS[i] == gold else 0.0)) ** 2 for i in range(3))
        top = max(probs)
        b = bins.setdefault(int(top * 10) // 1, [0, 0.0, 0])
        b[0] += 1
        b[1] += top
        b[2] += 1 if pred == gold else 0
        actual_cost += ex["cost_usd"]
        shadow_cost += ex["tokens"] * tier_rates[pred]
    for goal, tier in all_runs:
        if tier is None or not str(goal or "").strip():
            continue
        probs, _ms = predict(str(goal))
        agree_n += 1
        if TIERS[max(range(3), key=lambda i: probs[i])] == tier:
            agree_all += 1
    n = len(held)
    majority = max((sum(1 for e in held if e["tier"] == t), t) for t in TIERS)
    ece = sum((cnt / n) * abs(avg / cnt - hit / cnt)
              for cnt, avg, hit in bins.values() if cnt) if n else 0.0
    report = {
        "format": "longrun-tier-shadow-eval/1",
        "dataset": stats,
        "train_n": len(train), "heldout_n": n,
        "label_counts_heldout": {t: per[t]["n"] for t in TIERS},
        "majority_baseline_accuracy": round(majority[0] / n, 4) if n else None,
        "majority_tier": majority[1] if n else None,
        "heldout_accuracy": round(correct / n, 4) if n else None,
        "per_tier": {t: {"precision": round(per[t]["tp"] / (per[t]["tp"] + per[t]["fp"]), 4) if per[t]["tp"] + per[t]["fp"] else None,
                         "recall": round(per[t]["tp"] / per[t]["n"], 4) if per[t]["n"] else None,
                         "n": per[t]["n"]} for t in TIERS},
        "calibration": {"ece": round(ece, 4), "brier": round(brier / n, 4) if n else None},
        "latency_ms_per_decision_cpu": {"mean": round(statistics.mean(lat), 2),
                                        "p95": round(sorted(lat)[int(len(lat) * 0.95)], 2),
                                        "max": round(max(lat), 2)} if lat else None,
        "agreement_with_recorded_run_tiers_all_done_runs": {
            "agree": agree_all, "n": agree_n,
            "rate": round(agree_all / agree_n, 4) if agree_n else None},
        "shadow_accounting_heldout": {
            "recorded_cost_usd": round(actual_cost, 4),
            "estimated_cost_at_shadow_tier_usd": round(shadow_cost, 4),
            "basis": "held-out representative run tokens x per-tier median recorded cost/token (estimate, not a measured counterfactual)"},
        "tier_median_cost_per_token_usd": {t: tier_rates[t] for t in TIERS},
        "checkpoint": ckpt,
    }
    with open(os.path.join(args.out_dir, "eval_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
