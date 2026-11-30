#!/usr/bin/env python3
"""Step-level counterfactual intervention over ONE recorded tool call (HD-1).

CausalFlow (arXiv:2605.25338) turns a failed trace into an attribution by
re-executing a step with ONE fact changed and comparing the outcome: a step
whose intervention flips the result carries the responsibility. Longrun logged
the steps but could not run the intervention — every explanation it wrote was
correlational (`.agent/docs/plans/2026-11/2026-11-13_harness-debugging.md` HD-1).

This module is the deterministic half of that instrument: it builds the
intervention request for a card and compares the two observations. Execution
belongs to the ONE gated door (`api_v02.gated_call`), so a counterfactual runs
under the same policy, approvals and workspace as a normal call.

Two boundaries are deliberate:

* **Pure steps only.** Re-executing a write is not a counterfactual, it is a
  duplicate effect. The scope/approval gate is not asked to decide that: a
  `fs.read`/`glob`/`diff` card is pure by construction, and a shell card is
  accepted only when `shellread.reads_only` proves BOTH the recorded command and
  the changed one pure (arXiv:2606.09071 — the intervention is a diagnosis-
  specific patch whose descendants are pure, so the outcome flip is evidence).
* **The live tree is the environment.** Nothing is frozen or restored, so the
  result is labelled `live-tree`; a writer card from the prefix is reported as
  a caveat, never hidden.

Pure: no server import, no model, no store write.
"""
import json

from longrun.harness import shellread

# The tools whose execution has no environment effect: re-running one with a
# different argument changes only what the agent OBSERVES. Deliberately a list,
# not a heuristic — a new read-only tool is added here in the same commit.
READ_ONLY = frozenset(("fs.read", "glob", "glob.list", "diff"))
# The one tool whose purity depends on its ARGUMENTS, so it is classified per
# card instead of being listed: 1076 live shell commands, 983 of them `shell.exec`
# (measured 2026-11-18) — refusing the whole tool left the counterfactual with no
# eligible card at all (round 11's measured limit: 0 read-only cards live).
SHELL_TOOLS = frozenset(("shell", "shell.exec", "terminal"))

MAX_ARGS = 20
# The most steps one chain intervention may name. CausalFlow scores a CHAIN of
# steps, so the cost is one replay per step; the cap keeps one call bounded
# instead of letting a whole transcript be replayed.
CHAIN_MAX = 12


def _command(args):
    return str((args or {}).get("command") or "") if isinstance(args, dict) else ""


def plan(card, change):
    """The intervention request for `card`, or `{"error": ...}`.

    `change` is the argument patch: either the flat patch itself
    (`{"path": "other.py"}`) or `{"args": {...}}`. It must differ from the card's
    recorded arguments — a counterfactual that changes nothing is a re-run.
    """
    if not isinstance(card, dict) or not str(card.get("tool") or "").strip():
        return {"error": "a recorded card is required"}
    tool = str(card.get("tool")).strip()
    is_shell = tool in SHELL_TOOLS
    if tool not in READ_ONLY and not is_shell:
        return {"error": "tool %r is not read-only: re-executing it would duplicate "
                         "a side effect instead of testing one fact" % tool}
    if not isinstance(change, dict):
        return {"error": "change must be an object of arguments"}
    if "args" in change and not isinstance(change.get("args"), dict):
        return {"error": "change.args must be an object"}
    patch = change.get("args") if isinstance(change.get("args"), dict) else change
    if not isinstance(patch, dict) or not patch:
        return {"error": "the change is empty: a counterfactual must change one fact"}
    raw = card.get("args")
    if isinstance(raw, dict):
        base = dict(raw)
    elif isinstance(raw, str):
        try:
            base = json.loads(raw) if raw.strip() else {}
        except ValueError:
            return {"error": "the card's args are not JSON"}
    else:
        base = {}
    if not isinstance(base, dict):
        return {"error": "the card's args are not an object"}
    changed = {k: v for k, v in patch.items() if base.get(k) != v}
    if not changed:
        return {"error": "the change does not differ from the recorded arguments"}
    args = dict(base)
    args.update(changed)
    if len(args) > MAX_ARGS:
        return {"error": "too many arguments (%d > %d)" % (len(args), MAX_ARGS)}
    purity = ""
    if is_shell:
        # BOTH sides must be pure: a replay whose NEW command writes is not an
        # intervention, it is a second experiment.
        ok_before, why_before = shellread.reads_only(_command(base))
        if not ok_before:
            return {"error": "the recorded shell command is not pure (%s): "
                             "re-executing it would duplicate an effect" % why_before}
        ok_after, why_after = shellread.reads_only(_command(args))
        if not ok_after:
            return {"error": "the changed shell command is not pure (%s): an "
                             "intervention must not turn a read into an effect"
                             % why_after}
        purity = "read-only shell command"
    return {"tool": tool, "args": args, "changed": sorted(changed),
            "original_args": base, "purity": purity or "read-only tool"}


def _short(value, limit=80):
    try:
        text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) \
            else value
    except (TypeError, ValueError):
        text = str(value)
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "…"


def _view(ok, exit_code, error, result):
    text = str(result or "")
    return {"ok": bool(ok), "exit_code": exit_code,
            "error": str(error or "")[:200], "result": text[:400],
            "result_chars": len(text)}


def compare(card, result, observation=""):
    """Same / different observation between the card and the re-execution.

    `result` is the raw tool dict; `observation` is what the SAME renderer the
    chat loop uses would have persisted into the card's `result` (the loop stores
    the rendered observation when the tool has no `stdout` — fs.read's payload is
    `content`). Comparison is on the FULL text, never on the truncated view the
    response carries: a diff that exists past 400 chars still counts.
    """
    if not isinstance(result, dict):
        return {"same": False, "changed": ["missing-result"],
                "verdict": "no-result",
                "before": _view(card.get("ok"), card.get("exit_code"),
                                card.get("error"), card.get("result")),
                "after": None}
    seen = observation or result.get("stdout") or result.get("content") \
        or result.get("result") or ""
    before = {"ok": bool(card.get("ok")), "exit_code": card.get("exit_code"),
              "error": str(card.get("error") or ""),
              "result": str(card.get("result") or "")}
    after = {"ok": bool(result.get("ok")), "exit_code": result.get("exit_code"),
             "error": str(result.get("stderr") or result.get("error") or ""),
             "result": str(seen)}
    changed = [k for k in ("ok", "exit_code", "error", "result")
               if before[k] != after[k]]
    return {"same": not changed, "changed": changed,
            "verdict": "same-observation" if not changed else "different-observation",
            "before": _view(before["ok"], before["exit_code"], before["error"],
                            before["result"]),
            "after": _view(after["ok"], after["exit_code"], after["error"],
                           after["result"])}


def _changes(plan):
    """The argument moves the plan applied, as key/from/to triples."""
    plan = plan if isinstance(plan, dict) else {}
    orig = plan.get("original_args")
    new = plan.get("args")
    orig = orig if isinstance(orig, dict) else {}
    new = new if isinstance(new, dict) else {}
    keys = plan.get("changed") if isinstance(plan.get("changed"), list) else []
    return [{"key": str(k), "from": orig.get(k), "to": new.get(k)} for k in keys]


def _ok_side(side):
    return bool(side.get("ok")) if isinstance(side, dict) else False


def synthesize(plan, comparison):
    """The repair the moved fact implies, or a refusal naming why it is not one.

    A repair is a FACT the failure depended on, never a guess: it exists only
    when the intervention MOVED the outcome — the recorded call failed and the
    SAME call with ONE argument changed succeeded. Then the changed argument IS
    the defect and the re-execution is the proof. The other three outcomes are
    findings too and are named: `ok->ok` (nothing to repair), `fail->fail` (the
    changed fact is not the cause) and `ok->fail` (the changed fact is
    LOAD-BEARING — moving it INTRODUCED the failure). No execution, no model: a
    pure derivation from what `plan` and `compare` already produced.
    """
    if not isinstance(comparison, dict):
        return {"repair": False, "flip": "no-comparison", "changes": [],
                "why": "no comparison to synthesize from"}
    after = comparison.get("after")
    changes = _changes(plan)
    if not isinstance(after, dict):
        return {"repair": False, "flip": "no-observation", "changes": changes,
                "why": "the replay produced no observation to compare"}
    was_ok = _ok_side(comparison.get("before"))
    now_ok = _ok_side(after)
    label = ", ".join("%s=%s" % (c["key"], _short(c["to"])) for c in changes) \
        or "the changed fact"
    if not was_ok and now_ok:
        return {"repair": True, "flip": "fail->ok",
                "tool": (plan or {}).get("tool") if isinstance(plan, dict) else None,
                "changes": changes,
                "why": ("the recorded call failed and the same call succeeds with "
                        "%s — the failure depended on it" % label),
                "confidence": "single-fact flip"}
    if was_ok and not now_ok:
        return {"repair": False, "flip": "ok->fail", "changes": changes,
                "why": ("the changed fact INTRODUCED the failure: %s is "
                        "load-bearing, not the repair" % label)}
    if was_ok and now_ok:
        return {"repair": False, "flip": "ok->ok", "changes": changes,
                "why": "the recorded call already succeeded: no failure to repair"}
    return {"repair": False, "flip": "fail->fail", "changes": changes,
            "why": ("the call fails with %s too: the changed fact is not the "
                    "cause" % label)}


def score(steps):
    """CausalFlow causal responsibility over a CHAIN of step interventions.

    `synthesize` scores ONE fact. CausalFlow (arXiv:2605.25338) models a trace as
    a chain of dependent steps and scores each by the INDICATOR that replacing it
    alone flips the final outcome to success — `CRS(si) = I[V(τ′)=1]`. `steps` is
    the ordered list of per-step records the chain runner produced, each shaped
    like what `counterfactual_run` returns for one handle:

        {"handle": "#h", "tool": "...", "repair": {...}}      # a replayed step
        {"handle": "#h", "refused": True, "error": "..."}      # a refused step

    (extra keys are ignored). A step's CRS is 1 iff its `repair.repair` is true,
    i.e. the single-fact replay took the call from fail to ok. The chain's verdict
    names EVERY step with CRS 1:

    * exactly one -> that step is the culprit: the chain has a single responsible
      step and the ranking's head is it;
    * several     -> each flips the outcome alone, so the trace has NO unique cause
      and the ranking is a tie at the top (never broken by position);
    * none        -> no single fact explains the failure: either every eligible
      step already succeeded, or the failure needs a COMBINATION — the single-fact
      instrument cannot attribute the chain and says so instead of inventing one.

    A refused step (a write, an unknown card) is scored 0 and counted, never
    dropped: the chain reports what it could not replay. Pure: a derivation from
    `synthesize`'s output, no execution, no model.
    """
    if not isinstance(steps, list):
        return {"verdict": "no-chain", "culprit": None, "ranking": [],
                "steps": [], "count": {"total": 0, "responsible": 0, "refused": 0},
                "note": "steps must be a list of per-step intervention records"}
    rows = []
    responsible = []
    refused = 0
    for i, raw in enumerate(steps):
        step = raw if isinstance(raw, dict) else {}
        handle = str(step.get("handle") or step.get("card") or "#%d" % (i + 1))
        tool = step.get("tool")
        if step.get("refused") or step.get("error"):
            refused += 1
            rows.append({"handle": handle, "tool": tool, "crs": 0,
                         "flip": "not-replayed",
                         "why": str(step.get("error") or step.get("refused"))[:200]})
            continue
        rep = step.get("repair") if isinstance(step.get("repair"), dict) else {}
        crs = 1 if rep.get("repair") else 0
        if crs:
            responsible.append(handle)
        rows.append({"handle": handle, "tool": tool, "crs": crs,
                     "flip": rep.get("flip") or "unknown",
                     "why": str(rep.get("why") or "")[:200]})
    total = len(rows)
    if not total:
        verdict, culprit = "empty", None
        note = "no steps: nothing to attribute"
    elif len(responsible) == 1:
        verdict, culprit = "single-culprit", responsible[0]
        note = ("step %s alone flips the outcome: it is the chain's responsible "
                "step" % responsible[0])
    elif len(responsible) > 1:
        verdict, culprit = "multiple-sufficient", None
        note = ("%d steps each flip the outcome alone (%s): the trace has no unique "
                "cause — the ranking is a tie at the top"
                % (len(responsible), ", ".join(responsible)))
    else:
        verdict, culprit = "no-single-culprit", None
        note = ("no single step flips the outcome: the failure is not attributable "
                "to one changed fact (it needs a combination, or every eligible step "
                "already succeeded)")
    return {"verdict": verdict, "culprit": culprit, "ranking": responsible,
            "steps": rows,
            "count": {"total": total, "responsible": len(responsible),
                      "refused": refused},
            "note": note}
