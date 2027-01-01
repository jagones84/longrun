"""Visual-artifact commit gate — data in, verdict out.

2027-01-01 (operator mandate, Case 2). The operator's session A44 confessed:
*"I committed three re-rendered pages without ever looking at the result, and my
only proof was a schema gate."* A schema or structural gate cannot SEE a render —
the harness was accepting a PROXY (green schema) for the OUTCOME (the page was
looked at). This module owns the RULE: which paths are VISUAL artifacts, and
whether visual evidence recorded in the current window covers them.

The ACT of looking (which spends a vision-model call) lives in
`harness/execution/visual_verify.py` — this module stays pure: no app imports, no
network, and its only side effect is appending to its own evidence file. It lives
at the `harness/` ROOT, not in `harness/checks/`: `evolve.commit` and repogit's
commit door CALL it, so it is a live seam, not a survey (2027-01-01 move).
"""
import json
import os
import time

#: What a schema/test gate cannot see. `docs/diagrams/*` and any rendered page are
#: covered by their extension; `.js`/`.css` are CODE (pinned by the battery), not
#: a render, so they are deliberately NOT here.
VISUAL_EXTS = frozenset((".html", ".htm", ".svg", ".png", ".jpg", ".jpeg",
                         ".gif", ".webp", ".avif"))
EVIDENCE_NAME = "visual_evidence.jsonl"
DEFAULT_TTL_SECS = 1800


def _data_dir():
    return os.environ.get("LONGRUN_DATA_DIR") or os.path.join(
        os.path.expanduser("~"), ".longrun", "data")


def evidence_path(data_dir=None):
    base = str(data_dir) if data_dir else _data_dir()
    return os.path.join(base, EVIDENCE_NAME)


def _clean(path):
    return str(path or "").strip().strip('"')


def visual_artifacts(paths):
    """The subset of `paths` that must be LOOKED AT, not merely schema-checked."""
    out = []
    for p in paths or []:
        s = _clean(p)
        if not s or s in out:
            continue
        if os.path.splitext(s)[1].lower() in VISUAL_EXTS:
            out.append(s)
    return out


def record(artifacts, viewer, note="", image="", data_dir=None, ts=None):
    """Append ONE visual-evidence row (never raises). Returns the row."""
    row = {"ts": float(ts if ts is not None else time.time()),
           "artifacts": [str(a) for a in (artifacts or []) if _clean(a)],
           "viewer": str(viewer or "").strip(),
           "note": str(note or "")[:2000],
           "image": str(image or "")}
    try:
        p = evidence_path(data_dir)
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    except Exception:  # noqa: BLE001 — bookkeeping must never break the caller
        pass
    return row


def load(data_dir=None, limit=200):
    """The recorded evidence rows, newest last (a corrupt line is skipped)."""
    rows = []
    try:
        with open(evidence_path(data_dir), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:  # noqa: BLE001 — one bad row is not the file
                    pass
    except Exception:  # noqa: BLE001 — no store yet is an empty store
        return []
    return rows[-int(limit):] if limit else rows


def verdict(paths, data_dir=None, now=None, ttl_secs=DEFAULT_TTL_SECS):
    """`(ok, reason)` for committing `paths` NOW.

    `ok` requires recorded looks, inside the window, whose UNION covers every
    visual artifact in this change AND each naming the viewer that did the
    looking. One row per artifact is the natural shape of
    `visual_verify --artifact <path>` runs (autodebug
    20260101-0015: four rows, four artifacts, still refused), so coverage is
    judged over the union of viewer-named rows, never per row. A row with no
    viewer is evidence that NOBODY watched the render and never counts.
    """
    now = float(now if now is not None else time.time())
    want = {os.path.basename(_clean(p)) for p in paths or [] if _clean(p)}
    if not want:
        return True, "no visual artifact in this change"
    covered = set()
    covered_any = set()
    best = None
    for row in load(data_dir):
        ts = row.get("ts")
        if not isinstance(ts, (int, float)) or now - float(ts) > ttl_secs:
            continue
        got = {os.path.basename(_clean(a)) for a in (row.get("artifacts") or [])}
        covered_any |= got
        if str(row.get("viewer") or "").strip():
            covered |= got
            best = row
    if want <= covered_any and not want <= covered:
        return False, (
            "visual-artifact commit BLOCKED: evidence rows cover %s but name NO "
            "viewer for part of the change — the uncovered part was NOT watched. Configure a "
            "vision model (pin `roles.vision` in config/routing.yaml) and re-run "
            "`python3 -m longrun.harness.execution.visual_verify`."
            % ", ".join(sorted(want)))
    if not want <= covered:
        return False, (
            "visual-artifact commit BLOCKED: %d visual artifact(s) changed with no "
            "visual verification in the last %d min — %s. A schema or test gate "
            "cannot see a render: LOOK at the rendered result and record it with "
            "`python3 -m longrun.harness.execution.visual_verify --artifact <path> "
            "--image <render.png>`, then commit. (2027-01-01 mandate: three diagram "
            "pages were committed purely on a schema gate.)"
            % (len(want), max(1, int(ttl_secs // 60)), ", ".join(sorted(want))))
    if not str(best.get("viewer") or "").strip():
        return False, (
            "visual-artifact commit BLOCKED: an evidence row covers %s but names NO "
            "viewer for part of the change — the uncovered part was NOT watched. Configure a "
            "vision model (pin `roles.vision` in config/routing.yaml) and re-run "
            "`python3 -m longrun.harness.execution.visual_verify`."
            % ", ".join(sorted(want)))
    return True, ("visual evidence by %s at %s covers %s"
                  % (best.get("viewer"), time.strftime(
                      "%Y-%m-%d %H:%M:%S", time.localtime(float(best["ts"]))),
                     ", ".join(sorted(want))))


def derived_artifacts():
    """Paths declared MACHINE-GENERATED in `config/docs.yaml` (`doc_review.generated`).

    Measured 2027-01-01 while landing this gate: `scripts/check.sh` step 9
    auto-regenerates `docs/diagrams/longrun-architecture-inventory.html` on every
    release, so requiring a LOOK on it would block every commit forever. A derived
    file's content is a pure function of the verified source — no judgement is
    involved and a look adds nothing. The list is CONFIG (one home, same key the
    doc-review machinery already uses), never a literal in this module; hand-authored
    or tool-rendered pages (the Archify diagrams) are deliberately NOT in it.
    """
    try:
        import yaml
        from longrun.util import paths as _p
        cfg_path = os.path.join(str(_p.REPO_ROOT), "config", "docs.yaml")
        with open(cfg_path, encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh) or {}
        gen = ((cfg.get("doc_review") or {}).get("generated")) or []
        return [str(x).strip() for x in gen if str(x).strip()]
    except Exception:  # noqa: BLE001 — no declared list means nothing is skipped
        return []


def gate(paths, data_dir=None, now=None, ttl_secs=DEFAULT_TTL_SECS):
    """`(ok, reason, artifacts)` for a commit whose change set is `paths`.

    THE one entry point every commit door calls, so `evolve.commit` and the
    source-control `commit` share a single rule instead of two copies. Visual
    artifacts declared MACHINE-GENERATED are skipped: their content cannot be wrong
    in a way a look would catch, because it is rewritten from the verified source.
    """
    art = visual_artifacts(paths)
    if not art:
        return True, "no visual artifact in this change", []
    derived = {os.path.basename(_clean(d)) for d in derived_artifacts()}
    need = [a for a in art if os.path.basename(_clean(a)) not in derived]
    if not need:
        return True, ("only machine-generated visual artifact(s): %s"
                      % ", ".join(sorted({os.path.basename(a) for a in art}))), []
    ok, why = verdict(need, data_dir=data_dir, now=now, ttl_secs=ttl_secs)
    return ok, why, need
