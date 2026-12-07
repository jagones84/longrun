#!/usr/bin/env python3
"""H2-7 — bounded evidence cycle; production execution is unavailable.

This is the whole recursion as ONE call, and it exists so the mechanism is
reachable and observable instead of being five modules nobody wires together.

What a cycle does, in the paper's order (`research/papers/harness2/
harness2_2610.14224.txt:225-368`):

1. **record** the run we want to learn from (`harness.record`);
2. **propose** with the two scoped editors (`harness.editors`) — conditioned on the
   reference run's failures, because the first step of a cycle has no contrast yet;
3. **probe** candidates independently with an injected offline runner;
4. **compose** supported candidates and execute the successor, retaining
   confounded reflection rows without writing a durable lesson;
5. report, and keep the last report in `<data>/harness/cycle/last.json`.

Bounds: `dry_run` is the default and stops after step 1 (record + library hits,
no model, no probe). Production refuses before editor spend: no supported
whole-run isolation exists. The number of candidates a round may PROBE is
`max_candidates`: each editor is told that budget, and if the two scopes together
still return more, the cycle keeps a scope-balanced deterministic subset and
names the deferred ones in the report (it no longer aborts the round). Injected
tests allow up to `max_candidates` independent trials plus one successor. No live
approval or adoption is available.
"""
import json
import os
import time

from longrun.harness.execution import compose as compose_mod
from longrun.harness.execution import editors as editors_mod
from longrun.harness import library as library_mod
from longrun.harness.execution import probe as probe_mod
from longrun.harness import record as record_mod
from longrun.util import paths
from longrun.util.fswrite import write_json

SCOPES = ("invariant", "domain")


def _cycle_dir():
    """`<harness>/cycle` — the last report lives here."""
    return os.path.join(record_mod.dir_path(), "cycle")


def last_path():
    """Path of the last cycle report."""
    return os.path.join(_cycle_dir(), "last.json")


def last():
    """The last cycle report, or None."""
    try:
        with open(last_path(), "r", encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def gate_stats(days=7):
    """How the harness's own interventions behave, read from the durable log.

    120fe6d79578: every turn that met at least one gate publishes ONE `harness.gates`
    event, and each entry carries whether REAL work followed that gate. `changed`
    counts those, so the panel answers "does this gate earn its tokens?" with a
    measured ratio instead of an opinion — the co-evolution the papers ask for
    (`2606.26300`: no fixed verifier stays valid as capability grows).

    Read-only and fail-open: an unreadable event log reports nothing.
    """
    out = {"days": days, "turns": 0, "kinds": []}
    try:
        from longrun.core import events as _ev
        cutoff = time.time() - float(days) * 86400
        rows = _ev.db().execute(
            "SELECT data FROM events WHERE kind = 'harness.gates' AND ts >= ? "
            "ORDER BY id DESC LIMIT 5000", (cutoff,)).fetchall()
    except Exception:  # noqa: BLE001 — a report must never break the panel
        return out
    agg = {}
    for row in rows:
        try:
            d = json.loads((row[0] if isinstance(row, (list, tuple)) else row) or "{}")
        except Exception:
            continue
        fired = d.get("fired") or []
        if not fired:
            continue
        out["turns"] += 1
        for f in fired:
            if not isinstance(f, dict):
                continue
            k = str(f.get("kind") or "?")
            rec = agg.setdefault(k, {"kind": k, "fired": 0, "changed": 0})
            rec["fired"] += 1
            if f.get("work_after"):
                rec["changed"] += 1
    out["kinds"] = sorted(agg.values(), key=lambda r: -r["fired"])
    return out


def status():
    """Everything the panel needs, read from real state (no constants)."""
    c = probe_mod.cfg()
    isolation = probe_mod.isolation_status()
    domains = {}
    try:
        base = os.path.join(record_mod.dir_path(), "library")
        for name in sorted(os.listdir(base)):
            if os.path.isdir(os.path.join(base, name)):
                domains[name] = len(library_mod.index(name)["entries"])
    except OSError:
        domains = {}
    return {
        "enabled": bool(c.get("enabled")),
        "ready": bool(c.get("enabled") and isolation["available"]),
        "isolation": isolation,
        "config": {"max_candidates": c.get("max_candidates"),
                   "max_steps": c.get("max_steps"),
                   "max_seconds": c.get("max_seconds"),
                   "repeats": c.get("repeats"),
                   "copy_max_mb": c.get("copy_max_mb")},
        "library": {"domains": domains, "entries": sum(domains.values())},
        "data_dir": paths.DATA_DIR,
        "cycle_dir": _cycle_dir(),
        "last": last(),
        "gates": gate_stats(),
    }


def _tax_empty():
    """The cycle's bill: what the improvement process itself spent (RSI-U)."""
    return {"propose": {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0},
            "probe": {"tokens": 0, "runs": 0, "measured": False},
            "total_tokens": 0}


def _tax_total(tax):
    tax["total_tokens"] = (int(tax["propose"]["prompt_tokens"])
                           + int(tax["propose"]["completion_tokens"])
                           + int(tax["probe"]["tokens"]))
    return tax


def _tax_propose_add(tax, usage):
    """Add ONE editor call's provider usage to the propose stage.

    `usage` is the router's own dict (`prompt_tokens`/`completion_tokens`); an
    empty dict means the provider reported nothing and the call is NOT counted,
    so the bill never invents a number.
    """
    if not isinstance(usage, dict) or not usage:
        return
    stage = tax["propose"]
    stage["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
    stage["completion_tokens"] += int(usage.get("completion_tokens") or 0)
    stage["calls"] += 1
    _tax_total(tax)


def _tax_probe_add(tax, record):
    """Add ONE probe run's spend, read from the record's own `budget.tokens`.

    The container gateway does not aggregate usage, so a run whose record carries
    no number is left uncounted and `measured` stays False for that stage — the
    report says "not measured" instead of a zero that looks free.
    """
    tokens = ((record or {}).get("budget") or {}).get("tokens")
    if isinstance(tokens, (int, float)):
        tax["probe"]["tokens"] += int(tokens)
        tax["probe"]["runs"] += 1
        tax["probe"]["measured"] = True
        _tax_total(tax)


def run(session_id=None, domain="general", dry_run=True, model=None, call=None,
        runner=None, c=None):
    """Run one cycle and return its report.

    Args:
        session_id: the session to learn from (its run becomes the reference).
        domain: the library bucket (a task family).
        dry_run: default True — record + library hits only, no model, no probe.
        model: model alias for the editors (ignored when `call` is given).
        call: injected editor model call (tests).
        runner: injected probe runner (tests).
        c: probe config override (tests).
    Returns:
        {"ts", "session", "domain", "dry_run", "status", "base", "library_hits",
         "proposals", "probe", "decision", "adopted", "refusals", "reason"?}
    """
    if not session_id:
        return {"status": "refused", "reason": "session_id required"}
    c = c or probe_mod.cfg()
    base = record_mod.build(session_id)
    if not base.get("steps"):
        return {"status": "refused", "reason": "the session has no tool steps to learn from"}
    record_mod.save(base)
    hits = library_mod.relevant(domain, base.get("goal") or "")
    failures = [s for s in base["steps"] if s.get("ok") is False]
    report = {
        "ts": round(time.time(), 3), "session": session_id, "domain": domain,
        "dry_run": bool(dry_run), "status": "dry-run",
        "workspace": base.get("workspace") or "",
        "base": {"run_id": base["run_id"], "steps": len(base["steps"]),
                 "failures": len(failures),
                 "error_classes": sorted({str(s.get("error") or "")[:60]
                                          for s in failures if s.get("error")}),
                 "deliverables": len(base.get("deliverables") or [])},
        "library_hits": [h.get("id") for h in hits],
        "proposals": [], "probe": None, "decision": "", "adopted": None,
        "refusals": [],
        "tax": _tax_empty(),
    }
    if dry_run:
        report["reason"] = "dry run: no editor calls or probes; production isolation is unavailable"
        return _save(report)
    if not c.get("enabled"):
        report["status"] = "refused"
        report["reason"] = "harness probe is disabled (LONGRUN_HARNESS_ENABLED=1)"
        return _save(report)
    if runner is None:
        isolation = probe_mod.isolation_status(c)
        if not isolation["available"]:
            report["status"] = "refused"
            report["reason"] = "whole-run unavailable: " + isolation["reason"]
            report["isolation"] = isolation
            return _save(report)

    cap = max(1, int(c.get("max_candidates") or 1))
    candidates, skips, names = [], [], []
    for scope in SCOPES:
        try:
            got = editors_mod.propose(scope, base, None, hits, model=model, call=call,
                                      domain=domain, exclude=names, limit=cap)
        except Exception as exc:
            # Provider errors can carry credentials; report the phase and class only.
            report.update(status="failed",
                          reason="%s editor failed: %s" % (scope, type(exc).__name__))
            return _save(report)
        candidates += got.get("candidates") or []
        _tax_propose_add(report["tax"], got.get("usage"))
        names = [c.get("name") for c in candidates]
        report["proposals"] += got.get("proposals") or []
        report["refusals"] += got.get("rejected") or []
        if got.get("skipped"):
            skips.append("%s: %s" % (scope, got["skipped"]))
    report["skipped"] = skips
    # R2 (2026-11-24): RRSI's pre-scoring regularizers (arXiv:2609.24972 §3.2).
    # A candidate that bundles more attributable edits than this round's budget,
    # or that encodes a term from the evolve split, is dropped BEFORE any probe:
    # a leaking candidate must never earn an inflated score that a later round
    # would treat as evidence. Off unless the caller asks for it.
    if c.get("regularize"):
        try:
            from longrun.harness import regularizer as _reg
            try:
                budget = max(1, int(c.get("edit_budget") or _reg.B_MAX))
            except (TypeError, ValueError):
                budget = _reg.B_MAX
            terms = [str(t) for t in (c.get("benchmark_terms") or []) if str(t).strip()]
            kept, dropped = [], []
            for cand in candidates:
                edits = _reg.count_edits(cand)
                if edits > budget:
                    dropped.append({"name": cand.get("name"), "rule": "edit-budget",
                                    "edits": edits, "budget": budget})
                    continue
                leak = _reg.leakage(cand, terms)
                if leak.get("leak"):
                    dropped.append({"name": cand.get("name"), "rule": "leakage",
                                    "hits": leak.get("hits")})
                    continue
                kept.append(cand)
            candidates = kept
            report["regularized"] = {"budget": budget,
                                     "screened_terms": len(terms),
                                     "dropped": dropped}
        except Exception:  # noqa: BLE001 — a screen must never break a cycle
            pass
    if not candidates:
        report["status"] = "no candidates"
        _dropped = (report.get("regularized") or {}).get("dropped") or []
        if _dropped:
            report["reason"] = ("the regularizer dropped %d candidate(s): %s"
                                % (len(_dropped), ", ".join(
                                    "%s (%s)" % (d.get("name"), d.get("rule"))
                                    for d in _dropped)))
        else:
            report["reason"] = (", ".join(skips)
                                or "; ".join(str(r.get("reason")) for r in report["refusals"])
                                or "the editors returned nothing")
        return _save(report)

    candidates, deferred = _take(candidates, cap)
    if deferred:
        report["deferred"] = deferred
        report["refusals"] += [{"name": d["name"], "reason": d["reason"]} for d in deferred]
    report["trials"], report["kept"], report["rejected"] = [], [], []
    scratch_ids, supported, targets = [], [], set()
    started = time.monotonic()
    try:
        group = probe_mod.trials(base, candidates, runner=runner, c=c)
        reference = group.get("reference") or base
        # The session's own record is not cycle spend: only a reference the probe
        # EXECUTED (a fresh record, not the object handed in) is billed.
        if reference is not base:
            _tax_probe_add(report["tax"], reference)
        for _row in group.get("trials") or []:
            _tax_probe_add(report["tax"], _row.get("record"))
        report["reference"] = {"run_id": reference.get("run_id"),
                               "steps": len(reference.get("steps") or []),
                               "model": reference.get("model") or "",
                               "evidence": reference.get("evidence") or {}}
        if group.get("digest"):
            report["reference"]["digest"] = group["digest"]
        if group.get("status") in ("refused", "failed", "skipped"):
            report["status"] = group.get("status")
            report["reason"] = group.get("reason") or "the reference run did not complete"
            report["isolation"] = group.get("isolation")
            return _save(report)
        # Each candidate differs from the SAME reference by ONE component. An
        # aggregate successful run cannot identify which of its edits helped.
        for row in group.get("trials") or []:
            candidate = row.get("candidate") or {}
            if row.get("probe_id"):
                scratch_ids.append(row["probe_id"])
            report["trials"].append(row)
            report["refusals"] += row.get("refusals") or []
            chosen = compose_mod.select(row.get("contrast"), [candidate])
            if row.get("status") == "ran" and chosen["adopt"]:
                target, _ = probe_mod.resolve_target(str(candidate.get("kind") or ""),
                                              candidate.get("name"))
                if target in targets:
                    report["refusals"].append(
                        {"name": candidate.get("name"), "reason": "same file as another selected candidate"})
                    continue
                targets.add(target)
                supported.append(candidate)
            else:
                report["rejected"] += chosen["rejected"] or [
                    {"name": candidate.get("name"),
                     "reason": row.get("reason") or chosen["decision"]}]
        if supported:
            budget_seconds = float(c.get("max_cycle_seconds")
                                   or probe_mod.DEFAULTS["max_cycle_seconds"])
            if time.monotonic() - started > budget_seconds:
                report["status"] = "budget"
                report["reason"] = "cycle time budget exhausted before the successor run"
                report["rejected"] += [{"name": s["name"], "reason": "cycle budget"}
                                       for s in supported]
            else:
                # Even selecting a single unchanged candidate gets another execution:
                # the paper returns an EXECUTED successor, not a selection opinion.
                successor = probe_mod.successor(base, supported, runner=runner, c=c)
                row = (successor.get("trials") or [{}])[0]
                if row.get("probe_id"):
                    scratch_ids.append(row["probe_id"])
                report["successor"] = row
                _tax_probe_add(report["tax"], row.get("record"))
                contrast = row.get("contrast") or {}
                applied_names = list((row.get("staged") or {}).keys())
                applied = [s for s in supported if s["name"] in applied_names] or supported
                chosen = compose_mod.select(contrast, applied)
                report["decision"] = chosen["decision"]
                report["probe"] = {"status": row.get("status"),
                                   "probe_id": row.get("probe_id"),
                                   "reason": row.get("reason"),
                                   "contrast": contrast.get("verdict")}
                report["contrast"] = {key: contrast.get(key) for key in
                                      ("verdict", "comparable", "steps", "errors", "deliverables")}
                if row.get("status") == "ran" and chosen["adopt"]:
                    report["kept"] = [s["name"] for s in chosen["kept"]]
                else:
                    report["rejected"] += chosen["rejected"]
        report["reflection"] = compose_mod.reflect(report["trials"], report.get("successor"))
        # I-5 (2026-11-23): name the HARNESS FIELDS this round edits, in the
        # vocabulary of arXiv:2611.25380 §3.4 (system prompt / tool schema /
        # skill / exemplar / planning). The report used to name only the
        # decision; a domain adapter is what an operator loads, so the round
        # says which fields compose and where two candidates collide.
        try:
            from longrun.harness import domain_adapter as _adapter
            report["genotype"] = _adapter.genotype(
                [{"kind": s.get("kind"), "name": s.get("name"),
                  "content": s.get("content")} for s in supported],
                domain=domain)
        except Exception:  # noqa: BLE001 — a report field must never break a cycle
            pass
        kept_objs = [s for s in supported if s.get("name") in (report.get("kept") or [])]
        report["proposal"] = _admit(group, report, kept_objs)
        report["status"] = "no adoption"
        report["reason"] = report["reflection"]["reason"]
    finally:
        if not c.get("keep"):
            for pid in scratch_ids:
                probe_mod.cleanup(pid)
    try:
        from longrun.util import improve
        improve.ledger_add("harness_cycle", domain=domain, session=session_id,
                           status=report["status"],
                           adopted=(report["adopted"] or {}).get("id") if report["adopted"] else "",
                           probe=(report["probe"] or {}).get("probe_id") or "",
                           tax_total=report["tax"]["total_tokens"],
                           tax_propose=report["tax"]["propose"]["prompt_tokens"],
                           tax_probe=report["tax"]["probe"]["tokens"],
                           tax_probe_measured=report["tax"]["probe"]["measured"])
    except Exception:  # noqa: BLE001 — an audit line must never break a cycle
        pass
    return _save(report)


def _take(candidates, cap):
    """Keep at most `cap` candidates, one slot per scope per round.

    The cap is a SPEND bound (one probe per candidate), so exceeding it must not
    abort the round — the editors are told the budget, and a model that ignores it
    would otherwise make production cycles impossible. Selection is deterministic
    and scope-balanced: round-robin over the proposing scopes, so a single verbose
    editor cannot starve the other dimension the paper measures separately
    (`research/papers/harness2/harness2_2610.14224.txt:628-643`). Every deferred
    candidate is returned with its reason so the report never hides the loss.

    Returns:
        (kept, deferred) — `deferred` is a list of {name, scope, reason}.
    """
    if len(candidates) <= cap:
        return list(candidates), []
    buckets, order = {}, []
    for candidate in candidates:
        scope = str(candidate.get("scope") or "")
        if scope not in buckets:
            buckets[scope] = []
            order.append(scope)
        buckets[scope].append(candidate)
    kept, deferred = [], []
    while True:
        progressed = False
        for scope in order:
            if not buckets[scope]:
                continue
            progressed = True
            candidate = buckets[scope].pop(0)
            if len(kept) < cap:
                kept.append(candidate)
            else:
                deferred.append({"name": candidate.get("name"), "scope": scope,
                                 "reason": "candidate cap (max_candidates=%d)" % cap})
        if not progressed:
            return kept, deferred


def _admit(group, report, kept):
    """Create a pending proposal ONLY for a verified matched experiment.

    The reference runs one frozen package; the successor runs the hardlinked
    variant that differs from it by the declared delta, so the two roles carry
    DIFFERENT package digests. Verification binds each role to its own digest and
    requires two distinct, cleanly removed container runs. An injected/offline
    cycle has no such binding, so it writes nothing.
    """
    base = str((group or {}).get("digest") or "")
    row = report.get("successor") or {}
    variant = str(row.get("digest") or "")
    run = row.get("run") or {}
    record = row.get("record") or {}
    evidence = record.get("evidence") or {}
    reference_run = (group or {}).get("reference_run") or {}
    reference_evidence = ((group or {}).get("reference") or {}).get("evidence") or {}
    verified = bool(
        base and variant and variant != base
        and run.get("cleanup_verified") is True
        and reference_run.get("cleanup_verified") is True
        and reference_run.get("digest") == base
        and run.get("digest") == variant
        and evidence.get("scope") == reference_evidence.get("scope") == "matched_container_run"
        and evidence.get("snapshot_digest") == variant
        and reference_evidence.get("snapshot_digest") == base
        and run.get("run_id")
        and run.get("run_id") != reference_run.get("run_id"))
    if not verified:
        return {"ok": False, "reason": "no verified matched experiment; nothing admitted"}
    rules = [c for c in kept or [] if c.get("kind") == "guardrail"]
    matrix_rows = [c for c in kept or [] if str(c.get("kind") or "").startswith("matrix_")]
    skill_rows = [c for c in kept or [] if c.get("kind") == "skill"]
    other = [c for c in kept or []
             if c not in rules and c not in matrix_rows and c not in skill_rows]
    destinations = [n for n, rows in (("rule", rules), ("matrix", matrix_rows),
                                      ("skill", skill_rows)) if rows]
    if len(destinations) > 1:
        # One experiment, one claim: the runs differ by ONE package, so the
        # evidence cannot say which half helped. Ask for two rounds instead of
        # attributing both.
        return {"ok": False,
                "reason": "the bundle mixes %s destinations; run one experiment per "
                          "destination" % " + ".join(destinations)}
    if other:
        return {"ok": False, "reason": "no approvable component in the verified experiment"}
    try:
        from longrun.util import improve
        evidence = {"verified": True, "snapshot_digest": base,
                    "variant_digest": variant,
                    "contrast": (report.get("contrast") or {}).get("verdict") or "",
                    "repeats": int(row.get("repeats") or 1),
                    "runs": [{"run_id": reference_run.get("run_id"), "role": "reference",
                              "digest": base, "cleanup_verified": True},
                             {"run_id": run.get("run_id"), "role": "successor",
                              "digest": variant, "cleanup_verified": True}]}
        if matrix_rows:
            import hashlib
            artifacts = [{"kind": c.get("kind"), "name": c.get("name"),
                          "content": c.get("content"),
                          "sha256": hashlib.sha256(
                              str(c.get("content") or "").encode("utf-8")).hexdigest()}
                         for c in matrix_rows]
            rec = improve.propose(
                "matrix", "\n\n".join(str(c.get("content") or "") for c in matrix_rows),
                reason="Harness2 matched run: %s" % (report.get("decision") or "selected"),
                ws=report.get("workspace") or None, origin="harness",
                experiment=evidence, artifacts=artifacts)
            return {"ok": True, "id": rec.get("id"), "status": rec.get("status"),
                    "artifacts": [a["name"] for a in artifacts]}
        if skill_rows:
            # c4da2b318a5b: a skill candidate used to be refused here ("no approvable
            # component") although the matched run really tested it at
            # skills/<category>/<name>/SKILL.md. It is now a content bundle: the
            # bytes approved are the bytes the experiment ran, installed at the
            # path it was tested.
            import hashlib
            from longrun.harness.execution import probe as probe_mod
            artifacts, texts = [], []
            for c in skill_rows:
                content = str(c.get("content") or "")
                target, why = probe_mod.resolve_target("skill", c.get("name"))
                if not target:
                    return {"ok": False, "reason": why}
                target = target.replace(os.sep, "/")
                artifacts.append({"kind": "skill_file", "name": c.get("name"),
                                  "content": content, "target": target,
                                  "sha256": hashlib.sha256(
                                      content.encode("utf-8")).hexdigest()})
                texts.append(content.strip())
            if not any(texts):
                return {"ok": False, "reason": "the skill candidate has no content"}
            rec = improve.propose(
                "skill", "\n\n".join(t for t in texts if t),
                reason="Harness2 matched run: %s" % (report.get("decision") or "selected"),
                ws=report.get("workspace") or None, origin="harness",
                experiment=evidence, artifacts=artifacts)
            return {"ok": True, "id": rec.get("id"), "status": rec.get("status"),
                    "artifacts": [a["target"] for a in artifacts]}
        texts = [str(c.get("content") or "").strip() for c in rules]
        texts = [t for t in texts if t]
        if not texts:
            return {"ok": False, "reason": "no approvable component in the verified experiment"}
        rec = improve.propose(
            "project", "\n\n".join(texts),
            reason="Harness2 matched run: %s" % (report.get("decision") or "selected"),
            ws=report.get("workspace") or None, origin="harness",
            experiment=evidence)
        return {"ok": True, "id": rec.get("id"), "status": rec.get("status")}
    except Exception as exc:  # noqa: BLE001 — admission must not break the report
        return {"ok": False, "reason": "%s: %s" % (type(exc).__name__, exc)}


def _save(report):
    """Persist the report and return it (a write failure never hides the run)."""
    try:
        os.makedirs(_cycle_dir(), exist_ok=True)
        write_json(last_path(), report)
    except Exception:  # noqa: BLE001
        pass
    return report
