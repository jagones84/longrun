#!/usr/bin/env python3
"""The autodebug register as a READ — the recursion metrics of the janitor loop.

The register (`<data home>/autodebug/`, the format owned by
`skills/core/autodebug/SKILL.md`) was write-only: nothing under `src/` read it
(grep-proven 2026-12-17), so the janitor's round cleared the OPEN queue and
nothing measured whether a fix HELD. Dedup scanned OPEN files only, therefore a
problem that came back after its `--FIXED` rename looked exactly like a brand-new
one — the same defect could be "fixed" every night and never noticed, and "each
round gets better" was asserted, never measured.

This module is the missing read. It parses the register as TEXT (never writes,
never renames, never deletes) and returns the round model:

  * `parse(text, name)` — one entry: frontmatter, the five sections, the pin guard.
  * `scan(dir)` — every entry, OPEN and CLOSED, plus the files it could not read.
  * `priority(entry)` — the janitor's own order: severity x occurrences.
  * `repeats(entries)` — a problem seen AFTER its fix closed: DECLARED
    (`repeat_of: <id>`, authoritative) or SUSPECTED (class-key similarity).
  * `report(entries)` — counts, the ordered open queue, the repeats, the
    protocol violations (a closed entry with NO `pin`/`pin_exempt`) and the
    per-day round series.
  * `prediction_outcomes(entries)` — the AHE gate's closing half (2026-12-25):
    every fix closed on/after `PREDICTION_GATE_DAY` must carry a falsifiable
    prediction, and each prediction is judged on the rounds after its fix —
    a repeat refutes it, a later quiet round verifies it, no later round
    leaves it `pending`.
  * `failure_mode_distribution(rep)` — the FIXED failure-mode enum, counted:
    the dominant modes triage follows (MAST-inspired; the free-text `category`
    could not be counted).
  * `graduations(entries, threshold)` — per-CLUSTER recurrence: a class seen N
    times must graduate to a DETERMINISTIC guard, not another LLM instance.
  * `maintenance_metrics(entries)` — opened/closed, mean-time-to-close,
    reopenings, the maintenance share of activity.
  * `reverify_plan`/`judge_pins`/`reopen_text` — the corpus re-verification: run
    each FIXED entry's pin and REOPEN the ones that regressed.
  * `render(report)` — the plain-text card the janitor's round and the operator read.

Pure: register text in, findings out. The CLI adapter (`core/forge.py`) owns the
directory and passes it in.
"""
from __future__ import annotations

import os
import re

FORMAT = "longrun-autodebug-register/1"
SUBDIR = "autodebug"          # <data home>/autodebug — the register's ONE name, in code
_FIXED = "--FIXED-"
_OBSOLETE = "--OBSOLETE-"
STATES = ("open", "fixed", "obsolete")
_SEVERITY = {"low": 1, "medium": 2, "high": 3, "critical": 4}
# A SUSPECTED repeat needs this much overlap of the class key (see `similarity`).
# Below it the two entries may still be the same problem: the register's author
# declares `repeat_of:` when they know, and the suspicion is a pointer, never a fact.
REPEAT_MIN = 0.5
# A trend needs at least this many days with activity, else `not-enough-data`
# (the same floor `skills_miner.impact` uses: n=1 ranks nothing).
TREND_MIN_DAYS = 3
# The AHE prediction gate's first day (2026-12-25, arXiv:2604.25850): a fix
# closed BEFORE this day predates the prediction requirement and is
# grandfathered; a fix closed on/after it must carry a falsifiable prediction
# (`prediction_fixes:`/`prediction_risks:`) or a concrete `prediction_exempt:`.
PREDICTION_GATE_DAY = "20261225"

# The failure-mode taxonomy — a FIXED, small enum (MAST-inspired multi-agent
# failure modes, arXiv:2503.13657). Every entry carries one `failure_mode:` so the
# register can be COUNTED by failure mode (the distribution below), not only by a
# free-text `category`. The harness stamps a deterministic best-effort value when
# it files a mechanically-observed entry (`failure_mode_source: deterministic`);
# the janitor may refine it (`failure_mode_source: janitor`). A value outside this
# enum is a register-check finding, never silently kept.
FAILURE_MODES = (
    "step_repetition",
    "reasoning_action_mismatch",
    "unaware_of_termination",
    "premature_verification",
    "incomplete_verification",
    "incorrect_verification",
    "tool_error",
    "environment",
    "other",
    "unknown",
)
#: `failure_mode_source` values — who decided the mode (the enum's second axis).
MODE_SOURCE_DETERMINISTIC = "deterministic"
MODE_SOURCE_JANITOR = "janitor"
FAILURE_MODE_SOURCES = (MODE_SOURCE_DETERMINISTIC, MODE_SOURCE_JANITOR)
#: The `<mode> <normalised-slug>` recurrence count at which a CLUSTER graduates:
#: the same failure CLASS seen this many times must be answered by a DETERMINISTIC
#: guard, not another LLM-handled instance. A code DEFAULT only — the live value is
#: `config/tools.yaml` `runtime.autodebug_graduation_threshold` (no literal in the
#: app path; the CLI adapter passes it in).
DEFAULT_GRADUATION_THRESHOLD = 3
#: Deterministic keyword map from a mechanically filed entry's slug/symptom to a
#: failure mode (best effort; first match wins). The janitor refines a miss.
_MODE_HINTS = (
    ("failed-repeat", "tool_error"),
    ("read-loop", "step_repetition"),
    ("successful-repeat", "step_repetition"),
    ("unreported", "incomplete_verification"),
    ("timeout", "environment"),
    ("permission", "environment"),
    ("repeat", "step_repetition"),
)
#: A pin that names a minted test (`<12hex>_<slug>.py`) is VERIFIABLE: the read can
#: prove the file exists. A prose pin (no minted id) is not machine-checkable here.
_PIN_ID = re.compile(r"^[0-9a-f]{12}")

_WORD = re.compile(r"[a-z0-9_]+")
_STOP = frozenset((
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "of", "to", "in", "on", "at",
    "and", "or", "not", "no", "as", "by", "for", "with", "from", "into", "over", "out", "then",
    "than", "that", "this", "these", "those", "it", "its", "was", "when", "while", "after",
    "before", "does", "do", "did", "has", "have", "had", "but", "so", "if", "only", "also",
    "one", "two", "first", "last", "next", "own", "same", "each", "every", "any", "all",
))


def register_dir(home_dir):
    """The register directory under a data home (`paths.HOME_DIR`)."""
    return os.path.join(str(home_dir or ""), SUBDIR)


def _day(stamp):
    """`2026-12-17 07:15` / `2026-12-17` / `20261217` -> `20261217` ("" when absent)."""
    return "".join(ch for ch in str(stamp or "")[:10] if ch.isdigit())


def _fm_match(text):
    """The first delimited frontmatter block before the first heading, or None.

    A split-frontmatter entry carries stray key lines before the block, so the
    block is searched for anywhere in the head (text before the first `# `
    heading) instead of anchored at byte 0; the body after the heading is
    never mistaken for frontmatter.
    """
    text = str(text or "")
    lines = text.splitlines(keepends=True)
    start = fm_start = None
    off = 0
    for line in lines:
        if start is None and line.startswith("# "):
            return None
        if line.strip() == "---":
            if start is None:
                start, fm_start = off, off + len(line)
            else:
                return (text[fm_start:off], start, off + len(line))
        off += len(line)
    return None


def _preamble(text):
    """Text before the frontmatter block; empty when there is no block and no heading.

    Only this region may supply fallback keys: a `prediction_fixes:` mention
    in the body must never satisfy the strict gate.
    """
    text = str(text or "")
    m = _fm_match(text)
    if m:
        return text[:m[1]]
    parts = re.split(r"(?m)^# ", text, maxsplit=1)
    return parts[0] if len(parts) > 1 else ""


def _frontmatter(text):
    """(frontmatter dict, body) — tolerant: no block means no keys."""
    m = _fm_match(text)
    if not m:
        return {}, str(text or "")
    out = {}
    for line in m[0].splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition(":")
            out[k.strip().lower()] = v.strip().strip('"').strip("'")
    return out, str(text)[m[2]:]


def _sections(body):
    """{lowercased heading: text} for the `## <heading>` blocks of an entry."""
    out, cur = {}, None
    for line in str(body or "").splitlines():
        if line.startswith("## "):
            cur = line[3:].strip().lower()
            out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def _words(*parts):
    """The class key's tokens: what was wrong + the suspected cause."""
    out = set()
    for part in parts:
        for w in _WORD.findall(str(part or "").lower()):
            if len(w) > 2 and w not in _STOP:
                out.add(w)
    return out


def _int(value, default=1):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def classify_failure_mode(*parts):
    """Deterministic best-effort failure_mode for a mechanically filed entry.

    The harness KNOWS the crossing kind when it writes the file, so it passes the
    mode explicitly; this is the fallback for an entry that carries no
    `failure_mode:` (a legacy file) — keyed on the slug/symptom text. It never
    guesses: a text with no hint is `unknown`, the enum's honest floor.
    """
    text = " ".join(str(p or "") for p in parts).lower()
    for needle, mode in _MODE_HINTS:
        if needle in text:
            return mode
    return "unknown"


def normalise_slug(name):
    """The stable CLASS token of an entry id — the date/session/hash stripped.

    `20261226-1224-architect-read-loop-successful-repeat` -> `read-loop-successful-repeat`
    (the `YYYYMMDD-HHMM`, the `<session>` token and any hex hash dropped). Two
    entries of the same class share this token, so they CLUSTER irrespective of
    who filed them or when.
    """
    base = os.path.splitext(str(name or ""))[0]
    for suffix in (_FIXED, _OBSOLETE):
        if suffix in base:
            base = base.split(suffix, 1)[0]
    # 2026-12-31: strip the WHOLE filing stamp `YYYYMMDD-HHMM-`. The token loop
    # below drops the 8-digit DATE but kept the 4-digit CLOCK, so two entries of
    # the SAME class filed at different minutes never clustered (`…-1600-…` vs
    # `…-1601-…`): the determinism-graduation counter could never fire on real
    # files, only on fixtures that shared a clock. The docstring always promised
    # the HHMM is dropped — this makes the code match it.
    base = re.sub(r"^\d{8}-\d{4}-", "", base)
    out = []
    for tok in re.split(r"[^a-z0-9]+", base.lower()):
        if not tok:
            continue
        if re.fullmatch(r"\d{5,}", tok):      # a residual date/hash stamp (20261226)
            continue
        if re.fullmatch(r"[0-9a-f]{8,}", tok):  # a session id / md5 short hash
            continue
        out.append(tok)
    return "-".join(out)


def cluster_key(entry):
    """The recurrence cluster an entry belongs to: `<failure_mode> <class slug>`.

    The determinism-graduation key (D4): the SAME failure mode recurring on the
    SAME class slug is one class, and a class seen N times must graduate to a
    deterministic guard instead of a fresh LLM-handled fix.
    """
    mode = str(entry.get("failure_mode") or "unknown")
    return "%s %s" % (mode, normalise_slug(entry.get("name") or entry.get("id")))


def _pin_tokens(pin):
    """The individual pin spellings of a `pin:` field (split on `+`, `,`, newline)."""
    return [t.strip() for t in re.split(r"[+,\n]", str(pin or "")) if t.strip()]


def pin_tests(pin):
    """The minted test-id stems a `pin:` names — the VERIFIABLE part of a pin.

    Only a `<12hex>_<slug>[.py]` (or a bare `<12hex>`) token is machine-checkable:
    it is the content-hash test id `scripts/new_test.py` mints. A prose pin (a
    path with no minted id) is NOT returned — the read cannot run it.
    """
    out = []
    for tok in _pin_tokens(pin):
        base = os.path.basename(tok)
        if base.endswith(".py"):
            base = base[:-3]
        if _PIN_ID.match(base.lower()):
            out.append(base)
    return out


def pin_missing(entry, pin_root):
    """True when a `--FIXED` pin names a minted test id that resolves to NO file.

    Resolved against `pin_root` (the repo root): a stale pin whose slug drifted
    still resolves when a file with the SAME 12-hex id exists, so only a genuinely
    absent test is flagged. A pin with no minted id is not checkable -> False.
    """
    if not pin_root:
        return False
    root = str(pin_root)
    for tok in _pin_tokens(entry.get("pin")):
        base = os.path.basename(tok)
        if base.endswith(".py"):
            base = base[:-3]
        if not _PIN_ID.match(base.lower()):
            continue
        test_id = base[:12]
        direct = tok if os.path.isabs(tok) else os.path.join(root, tok)
        if os.path.exists(direct) or os.path.exists(direct + ".py"):
            continue
        tests_dir = os.path.join(root, "tests", "acceptance")
        try:
            names = os.listdir(tests_dir)
        except OSError:
            names = []
        if any(n.startswith(test_id) and n.endswith(".py") for n in names):
            continue
        return True
    return False


def _epoch(stamp):
    """`YYYY-MM-DD HH:MM[:SS]` / `YYYY-MM-DD` -> epoch seconds (None when absent)."""
    s = str(stamp or "").strip()
    if not s:
        return None
    import time as _time
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M",
                "%Y-%m-%d"):
        try:
            return _time.mktime(_time.strptime(s, fmt))
        except ValueError:
            continue
    return None


def parse(text, name=""):
    """ONE register entry from its file text. Never raises.

    The STATE comes from the filename suffix (the close protocol renames the
    file), with `status:` as the fallback for an entry that was not yet renamed.
    """
    fm, body = _frontmatter(text)
    sec = _sections(body)
    title = next((l[2:].strip() for l in body.splitlines() if l.startswith("# ")), "")
    # The guard is searched in the WHOLE file: the janitor's first fixed entry wrote
    # `pin:` in the frontmatter (20261216-2350-…--FIXED-20261217), and a reader that
    # looked only at the body called a compliant fix unguarded.
    pin = re.search(r"^pin:\s*(\S.*)$", str(text or ""), re.M)
    exempt = re.search(r"^pin_exempt:\s*(\S.*)$", str(text or ""), re.M)
    pred_exempt = re.search(r"^prediction_exempt:\s*(\S.*)$", str(text or ""), re.M)
    # Fallback restricted to the preamble before the frontmatter block: a
    # split-frontmatter entry (prediction lines BEFORE the first ---) yields
    # an empty fm, so fm-only lookup counted a compliant fix as unpredicted
    # (20261227-1200-…--FIXED-20261228). A body mention must never satisfy
    # the gate, so the search never scans past the block.
    _pre = _preamble(text)
    _pf = re.search(r"^prediction_fixes:\s*(\S.*)$", _pre, re.M)
    _pr = re.search(r"^prediction_risks:\s*(\S.*)$", _pre, re.M)
    pred_fixes = [s.strip() for s in
                  str(fm.get("prediction_fixes") or (_pf.group(1) if _pf else "")).split(";")
                  if s.strip()]
    pred_risks = [s.strip() for s in
                  str(fm.get("prediction_risks") or (_pr.group(1) if _pr else "")).split(";")
                  if s.strip()]
    state, closed_day = str(fm.get("status") or "").strip().lower(), ""
    if _FIXED in str(name):
        state, closed_day = "fixed", str(name).split(_FIXED, 1)[1][:8]
    elif _OBSOLETE in str(name):
        state, closed_day = "obsolete", str(name).split(_OBSOLETE, 1)[1][:8]
    if state not in STATES:
        state = "open"
    symptom = title or str(fm.get("id") or name)
    # A corpus re-verify (`reverify`) REOPENS a --FIXED entry whose pin failed: it
    # writes `reopened_at:` in place and flips `status:` back to open. The FILE
    # name stays `--FIXED-…` (the data home is never renamed: `coding-workflow`
    # §NEVER), so the read must let the reopen mark outrank the name suffix.
    reopened_at = str(fm.get("reopened_at") or "").strip()
    if reopened_at and state in ("fixed", "obsolete"):
        state, closed_day = "open", ""
    # failure_mode: the FIXED enum's value. An entry that carries the key keeps its
    # value (validated below); a legacy entry with no key falls back to the
    # deterministic classifier so the distribution never has a hole.
    mode_explicit = "failure_mode" in fm
    mode_raw = str(fm.get("failure_mode") or "").strip().lower()
    if mode_explicit and mode_raw:
        failure_mode = mode_raw
    else:
        failure_mode = classify_failure_mode(name, symptom, sec.get("suspected cause", ""))
    mode_source = str(fm.get("failure_mode_source") or "").strip().lower() \
        or MODE_SOURCE_DETERMINISTIC
    return {
        "name": str(name),
        "path": "",
        "id": str(fm.get("id") or os.path.splitext(str(name))[0]),
        "state": state,
        "status_raw": str(fm.get("status") or ""),
        "category": str(fm.get("category") or "other").strip().lower(),
        "severity": str(fm.get("severity") or "").strip().lower(),
        "occurrences": max(1, _int(fm.get("occurrences"), 1)),
        "session": str(fm.get("session") or ""),
        "found_at": str(fm.get("found_at") or ""),
        "last_seen": str(fm.get("last_seen") or ""),
        "fixed_at": str(fm.get("fixed_at") or ""),
        "repeat_of": str(fm.get("repeat_of") or ""),
        "reopened_at": reopened_at,
        "reopen_reason": str(fm.get("reopen_reason") or ""),
        "closed_day": closed_day,
        "symptom": symptom,
        "failure_mode": failure_mode,
        "failure_mode_source": mode_source,
        "failure_mode_explicit": mode_explicit,
        "failure_mode_valid": failure_mode in FAILURE_MODES,
        "pin": pin.group(1).strip() if pin else "",
        "pin_exempt": exempt.group(1).strip() if exempt else "",
        "prediction_fixes": pred_fixes,
        "prediction_risks": pred_risks,
        "prediction_exempt": pred_exempt.group(1).strip() if pred_exempt else "",
        "prediction_outcome": str(fm.get("prediction_outcome") or ""),
        "prediction_outcome_present": bool(str(fm.get("prediction_outcome") or "").strip()),
        "words": _words(symptom, sec.get("suspected cause", ""), fm.get("category") or ""),
    }


def scan(directory):
    """Every `*.md` in the register — OPEN and CLOSED — plus what could not be read."""
    entries, unreadable = [], []
    try:
        names = sorted(os.listdir(directory))
    except OSError as exc:
        return {"dir": directory, "entries": [], "unreadable": [{"name": "", "error": str(exc)}]}
    for name in names:
        if not name.endswith(".md"):
            continue
        path = os.path.join(directory, name)
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as exc:
            unreadable.append({"name": name, "error": str(exc)})
            continue
        entry = parse(text, name)
        entry["path"] = path
        entries.append(entry)
    return {"dir": directory, "entries": entries, "unreadable": unreadable}


def weight(entry):
    """An unknown severity weighs as `low`, never as zero (it still needs a look)."""
    return _SEVERITY.get(str(entry.get("severity") or "").lower(), 0) or 1


def priority(entry):
    """The janitor's own order: severity x occurrences first, oldest problem first."""
    return (-(weight(entry) * int(entry.get("occurrences") or 1)), str(entry.get("found_at") or ""))


def similarity(a, b):
    """Jaccard over two class keys — what makes two entries the SAME problem."""
    wa, wb = a.get("words") or set(), b.get("words") or set()
    if not wa or not wb:
        return 0.0
    return round(len(wa & wb) / len(wa | wb), 3)


def _closed_day(entry):
    """When a CLOSED entry stopped being open: the rename's date, else its own stamps.

    An OPEN entry has no close day — a REOPENED fix keeps `fixed_at` as history but
    is open again, so it must not count as closed (rounds/MTTC would double-count).
    """
    if entry.get("state") not in ("fixed", "obsolete"):
        return ""
    return entry.get("closed_day") or _day(entry.get("fixed_at")) or _day(entry.get("last_seen"))


def repeats(entries, threshold=REPEAT_MIN):
    """A problem seen AFTER its own fix closed — the honest "it came back" signal.

    DECLARED (`repeat_of: <id>`) is the author's own claim and is reported as
    written, dates included, so an inconsistent declaration is visible instead of
    silently dropped. SUSPECTED is the heuristic: the class key of an entry found
    after a FIXED one overlaps it — a pointer for the janitor to judge, never a
    claim. ONE row per entry: the declared original when declared, else the
    closest FIXED entry (a class can have several fixed copies).
    """
    entries = list(entries or ())
    # Only a CLOSED-BY-FIX entry can be repeated: an `--OBSOLETE` close means the
    # problem was superseded or never real, so a later sighting is new work, not a
    # fix that failed (and a `--FIXED` entry is the only thing a pin guards).
    originals = [e for e in entries if e.get("state") == "fixed"]
    declared, suspected = [], []
    for e in entries:
        day = _day(e.get("found_at"))
        if not day:
            continue
        cands = [c for c in originals
                 if c is not e and not (c.get("id") and c.get("id") == e.get("id"))]
        named = [c for c in cands if e.get("repeat_of") and e.get("repeat_of") == c.get("id")]
        if named:
            declared.append({"entry": e, "repeat_of": named[0],
                             "closed_on": _closed_day(named[0]), "seen_on": day})
            continue
        best = None
        for c in cands:
            cut = _closed_day(c)
            if not cut or cut >= day:
                continue                 # the fix came AFTER the sighting: not a repeat
            sim = similarity(e, c)
            if sim >= threshold and (best is None or sim > best[1]):
                best = (c, sim, cut)
        if best:
            suspected.append({"entry": e, "repeat_of": best[0], "similarity": best[1],
                              "closed_on": best[2], "seen_on": day})
    suspected.sort(key=lambda r: -r["similarity"])
    return declared, suspected


def prediction_outcomes(entries):
    """Each landed prediction, judged on the rounds AFTER its fix (AHE).

    The register itself is the recorded trajectory: a predicted fix is
    REFUTED when the problem came back (a declared or suspected repeat of the
    fixed entry), a predicted risk is REFUTED when an entry with that id was
    opened after the fix closed, and the prediction is VERIFIED when at least
    one later round exists and neither happened. With NO later round the
    outcome is `pending` — zero observation verifies nothing. The verdict is
    computed by `harness_evolution.verify_prediction`, never by the fixer's
    own claim; the janitor stamps it back as `prediction_outcome:` and a
    stamp that disagrees with this computation is a finding, not a fact.
    """
    from longrun.harness import harness_evolution
    entries = list(entries or ())
    declared, suspected = repeats(entries)
    came_back = {(r.get("repeat_of") or {}).get("id") for r in declared + suspected}
    days = sorted({_day(e.get("found_at")) for e in entries if _day(e.get("found_at"))}
                  | {_closed_day(e) for e in entries if _closed_day(e)})
    out = []
    for e in entries:
        if e.get("state") != "fixed":
            continue
        fixes = e.get("prediction_fixes") or []
        risks = e.get("prediction_risks") or []
        if not fixes and not risks:
            continue
        closed = _closed_day(e)
        later = [d for d in days if closed and d > closed]
        if not later:
            out.append({"id": e.get("id"), "outcome": "pending",
                        "recorded": e.get("prediction_outcome") or "",
                        "why": "no round after the fix yet"})
            continue
        seen = [f for f in fixes if f in came_back]
        regressed = [r for r in risks
                     if any(o.get("id") == r and _day(o.get("found_at")) > closed
                            for o in entries)]
        verdict = harness_evolution.verify_prediction(
            {"prediction": {"fixes": fixes, "risks": risks},
             "trial": {"recorded_trajectory": {"failures_seen": seen,
                                               "regressions": regressed}}})
        out.append({"id": e.get("id"), "outcome": verdict.get("outcome"),
                    "recorded": e.get("prediction_outcome") or "",
                    "refuted": verdict.get("refuted") or []})
    return out


def _row(entry):
    """The fields a reader acts on (the renderer's shape, not the whole entry)."""
    return {"id": entry.get("id"), "name": entry.get("name"), "state": entry.get("state"),
            "category": entry.get("category"), "severity": entry.get("severity") or "?",
            "occurrences": entry.get("occurrences"), "found_at": entry.get("found_at"),
            "symptom": entry.get("symptom"), "pin": entry.get("pin"),
            "pin_exempt": entry.get("pin_exempt"), "session": entry.get("session"),
            "failure_mode": entry.get("failure_mode") or "unknown",
            "failure_mode_source": entry.get("failure_mode_source") or "",
            "reopened_at": entry.get("reopened_at") or "",
            "prediction_outcome": entry.get("prediction_outcome") or "",
            "prediction_outcome_present": bool(entry.get("prediction_outcome_present")),
            "graduation": entry.get("graduation") or "",
            "has_prediction": bool(entry.get("prediction_fixes")
                                   or entry.get("prediction_risks")
                                   or entry.get("prediction_exempt"))}


def failure_mode_distribution(rep):
    """The failure modes a register CARRIES, counted — over the whole register.

    Counts every entry (open + closed) by `failure_mode`, plus the OPEN queue's own
    share, and names the DOMINANT modes (highest first, capped): triage priority
    follows the dominant modes, so a class repeating across entries is visible
    before its instances are worked one by one.
    """
    rows = (rep.get("open") or []) + (rep.get("closed") or [])
    counts, open_counts = {}, {}
    for r in rows:
        m = str(r.get("failure_mode") or "unknown")
        counts[m] = counts.get(m, 0) + 1
    for r in rep.get("open") or []:
        m = str(r.get("failure_mode") or "unknown")
        open_counts[m] = open_counts.get(m, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {"counts": counts, "open": open_counts,
            "dominant": [{"mode": m, "n": n} for m, n in ordered[:3] if n]}


def clusters(entries):
    """Recurrence per CLUSTER (`<failure_mode> <class slug>`): count + entry ids."""
    out = {}
    for e in entries or ():
        key = cluster_key(e)
        row = out.setdefault(key, {"cluster": key,
                                   "failure_mode": e.get("failure_mode") or "unknown",
                                   "slug": normalise_slug(e.get("name") or e.get("id")),
                                   "ids": [], "n": 0})
        row["ids"].append(e.get("id"))
        row["n"] += 1
    return out


def graduations(entries, threshold=DEFAULT_GRADUATION_THRESHOLD, graduated=None):
    """The clusters that reached the graduation threshold — a DETERMINISTIC-guard duty.

    A cluster at/over `threshold` recurs: the same failure mode on the same class
    slug has been "fixed" (or seen) this many times, so another LLM-handed instance
    is the wrong answer — the class needs a deterministic guard/fix. `graduated` is
    the durable record (a set/list of cluster keys already graduated); a key present
    there stays flagged but is marked `graduated: true`.
    """
    known = set(str(k) for k in (graduated or ()))
    out = []
    for key, row in sorted(clusters(entries).items()):
        if int(row["n"]) >= int(threshold or 0):
            out.append({"cluster": key, "failure_mode": row["failure_mode"],
                        "slug": row["slug"], "n": row["n"], "ids": list(row["ids"]),
                        "graduated": key in known})
    return out


def maintenance_metrics(entries, active_sessions=None, maintenance_sessions=None):
    """How the loop maintains itself over the period the register spans.

    Definition (explicit): the PERIOD is the whole register — every entry it holds,
    found or closed on any day. `opened` counts entries with a `found_at`, `closed`
    counts the fixed+obsolete ones, `mttc_secs` is the MEAN of (`fixed_at` -
    `found_at`) in seconds over the fixed entries that carry both stamps, and
    `reopenings` counts entries carrying a `reopened_at` (a fix that came back and
    was reopened by corpus re-verification). `share` is the MAINTENANCE SHARE of
    activity: `maintenance_sessions / active_sessions` when both are supplied by
    the caller (the janitor/autodebug round sessions over the total sessions active
    in the period, read from the routine run ledger / events), else None — the read
    owns the register, never the event log.
    """
    fixed = [e for e in entries or () if e.get("state") == "fixed"]
    opened = sum(1 for e in entries or () if _day(e.get("found_at")))
    closed = sum(1 for e in entries or () if e.get("state") in ("fixed", "obsolete"))
    reopenings = sum(1 for e in entries or () if e.get("reopened_at"))
    spans = []
    for e in fixed:
        a, b = _epoch(e.get("found_at")), _epoch(e.get("fixed_at"))
        if a is not None and b is not None and b >= a:
            spans.append(b - a)
    mttc = round(sum(spans) / len(spans), 1) if spans else None
    share = None
    try:
        if active_sessions and maintenance_sessions is not None:
            share = round(int(maintenance_sessions) / int(active_sessions), 3)
    except (TypeError, ValueError):
        share = None
    return {"opened": opened, "closed": closed, "mttc_secs": mttc,
            "mttc_n": len(spans), "reopenings": reopenings,
            "active_sessions": active_sessions, "maintenance_sessions": maintenance_sessions,
            "share": share}


def reverify_plan(entries, limit=0):
    """The FIXED entries carrying a VERIFIABLE pin — the corpus re-verification list.

    Only an entry whose `pin:` names a minted test (`pin_tests`) is re-run: a prose
    pin cannot be executed. Capped at `limit` (0 = no cap) so one round is bounded.
    """
    rows = []
    for e in entries or ():
        if e.get("state") != "fixed" or not e.get("pin"):
            continue
        tests = pin_tests(e.get("pin"))
        if not tests:
            continue
        rows.append({"id": e.get("id"), "name": e.get("name"), "path": e.get("path") or "",
                     "pin": e.get("pin"), "tests": tests})
    rows.sort(key=lambda r: str(r.get("id")))
    if limit and int(limit) > 0:
        rows = rows[:int(limit)]
    return rows


def judge_pins(rows, verdicts):
    """Split re-verified entries by their pin's outcome (True = every pin passed).

    `verdicts` maps a test stem to a pass/fail boolean. A row with any failing or
    unresolvable stem is REOPENED; a row whose every pin passed stays closed.
    """
    passed, reopened = [], []
    for r in rows:
        ok = bool(r.get("tests")) and all(bool((verdicts or {}).get(s)) for s in r["tests"])
        (passed if ok else reopened).append(r.get("id"))
    return {"checked": len(rows), "passed": passed, "reopened": reopened}


def reopen_text(text, when, reason, bump=1):
    """The in-place REOPEN of a closed entry: `status: open` + the reopen marks.

    Pure text transform (no I/O, no rename): bumps `occurrences` by `bump`, sets
    `status: open`, appends `reopened_at:`/`reopen_reason:` to the frontmatter and
    keeps the whole history (the entry body is untouched). Applied by the CLI
    adapter, which writes the returned text back to the SAME file — the data home
    is never moved/renamed (`coding-workflow` §NEVER), so `parse()` lets the
    reopen mark outrank the `--FIXED-` name suffix.
    """
    text = str(text or "")
    reason = re.sub(r"[\r\n]+", " ", str(reason or "")).strip()
    m = _fm_match(text)
    if not m:
        head = ("---\nstatus: open\noccurrences: %d\nreopened_at: %s\n"
                "reopen_reason: %s\n---\n" % (max(1, int(bump)), str(when), reason))
        return head + text
    body_start, block_end = m[1], m[2]
    lines = text[body_start:block_end].splitlines(keepends=True)
    delim = lines.pop() if lines else ""          # the closing `---` line
    inner = "".join(lines)
    occ = re.search(r"(?m)^occurrences:[ \t]*(\d+)[ \t]*$", inner)
    new_occ = max(1, (int(occ.group(1)) if occ else 1) + int(bump))
    if occ:
        inner = re.sub(r"(?m)^occurrences:[ \t]*\d+[ \t]*$",
                       "occurrences: %d" % new_occ, inner, count=1)
    else:
        inner = inner + "occurrences: %d\n" % new_occ
    if re.search(r"(?m)^status:", inner):
        inner = re.sub(r"(?m)^status:.*$", "status: open", inner, count=1)
    else:
        inner = inner + "status: open\n"
    inner = inner + "reopened_at: %s\nreopen_reason: %s\n" % (str(when), reason)
    return text[:body_start] + inner + delim + text[block_end:]


def report(entries, trend_min_days=TREND_MIN_DAYS, cluster_threshold=DEFAULT_GRADUATION_THRESHOLD,
           pin_root=None, graduated=None, active_sessions=None, maintenance_sessions=None):
    """The round model: the open queue, the closed history, the repeats, the trend.

    Extra read axes (all read-only): the failure-mode DISTRIBUTION, the
    determinism-GRADUATION clusters, the maintenance metrics, and the closure
    checks the `--strict` gate consumes (a `--FIXED` entry whose pin names no
    existing test, or whose recorded prediction is not verified, or whose
    `failure_mode` is outside the enum). `pin_root` enables the pin-existence
    check; the pure callers that pass none skip it.
    """
    entries = list(entries or ())
    open_entries = sorted([e for e in entries if e.get("state") == "open"], key=priority)
    closed = [e for e in entries if e.get("state") in ("fixed", "obsolete")]
    declared, suspected = repeats(entries)
    # The guard is the `--FIXED-` rename's own requirement (the skill's fix protocol);
    # an `--OBSOLETE-` entry needs its reason, never a pin.
    unguarded = [e for e in closed
                 if e.get("state") == "fixed" and not e.get("pin") and not e.get("pin_exempt")]
    # The AHE prediction gate (2026-12-25): a fix closed on/after the gate day
    # with no prediction and no exemption was admitted on the fixer's word
    # alone. Fixes closed before the gate day are grandfathered — the
    # requirement did not exist when they landed.
    unpredicted = [e for e in closed
                   if e.get("state") == "fixed"
                   and _closed_day(e) >= PREDICTION_GATE_DAY
                   and not (e.get("prediction_fixes") or e.get("prediction_risks"))
                   and not e.get("prediction_exempt")]
    outcomes = prediction_outcomes(entries)
    unverified = [o for o in outcomes
                  if o.get("outcome") in ("verified", "refuted")
                  and o.get("recorded") != o.get("outcome")]
    # Evidence-gated closure (item 2 gap): a `--FIXED` entry must name a test that
    # EXISTS, and its recorded prediction must be VERIFIED. A missing test file, or
    # a recorded `prediction_outcome:` that is not `verified` (pending/refuted),
    # means the close was admitted without the evidence — a `--strict` failure.
    pin_missing_entries = [e for e in closed
                           if e.get("state") == "fixed" and pin_missing(e, pin_root)]
    prediction_unclosed = [e for e in closed
                           if e.get("state") == "fixed"
                           and e.get("prediction_outcome_present")
                           and str(e.get("prediction_outcome")).strip().lower() != "verified"]
    # A failure_mode outside the FIXED enum is a finding, never silently kept.
    bad_mode = [e for e in entries
                if e.get("failure_mode_explicit") and not e.get("failure_mode_valid")]

    # Determinism graduation (item 4): clusters at/over the threshold get
    # `graduation: required` on each of their entries — the class needs a
    # deterministic guard, not another LLM instance.
    grad = graduations(entries, cluster_threshold, graduated)
    grad_ids = {i for g in grad for i in g["ids"]}
    for e in entries:
        if e.get("id") in grad_ids:
            e["graduation"] = "required"

    # A round is every day with activity: an entry FOUND that day or an entry it
    # CLOSED (a close-only day is a round too, and the trend's halves must see it).
    days = sorted({_day(e.get("found_at")) for e in entries if _day(e.get("found_at"))}
                  | {_closed_day(e) for e in closed if _closed_day(e)})
    rounds = []
    for day in days:
        rounds.append({
            "day": "%s-%s-%s" % (day[:4], day[4:6], day[6:8]),
            "opened": sum(1 for e in entries if _day(e.get("found_at")) == day),
            "closed": sum(1 for e in closed if _closed_day(e) == day),
            "repeats": sum(1 for r in declared + suspected if r["seen_on"] == day),
        })

    # The trend compares how many repeats the FIRST half of the active days carried
    # with the SECOND half. It is a count comparison on a tiny sample: the verdict
    # claims a direction only above `trend_min_days`, and `flat` is the honest floor.
    if len(rounds) < trend_min_days:
        trend = {"verdict": "not-enough-data", "days": len(rounds), "need": trend_min_days}
    else:
        half = len(rounds) // 2
        first = sum(r["repeats"] for r in rounds[:half])
        second = sum(r["repeats"] for r in rounds[half:])
        verdict = "improved" if second < first else ("worse" if second > first else "flat")
        trend = {"verdict": verdict, "days": len(rounds), "repeats_first_half": first,
                 "repeats_second_half": second}

    findings = []
    if not entries:
        findings.append({"kind": "empty-register",
                         "why": "no entry: the healthy state is silence, not a report"})
    if unguarded:
        findings.append({"kind": "unguarded-fix", "n": len(unguarded),
                         "ids": [e.get("id") for e in unguarded],
                         "why": "a --FIXED/--OBSOLETE entry with no pin: pin_exempt: or the "
                                "same problem returns unnoticed"})
    if unpredicted:
        findings.append({"kind": "unpredicted-fix", "n": len(unpredicted),
                         "ids": [e.get("id") for e in unpredicted],
                         "why": "a fix closed on/after the prediction gate day with no "
                                "prediction_fixes:/prediction_risks: (or prediction_exempt:) — "
                                "a self-edit with no falsifiable prediction is not admitted"})
    if pin_missing_entries:
        findings.append({"kind": "pin-missing", "n": len(pin_missing_entries),
                         "ids": [e.get("id") for e in pin_missing_entries],
                         "why": "a --FIXED entry pins a test id that resolves to NO file on "
                                "disk — a guard against a test that does not exist is not a "
                                "guard (corpus re-verify cannot run it)"})
    if prediction_unclosed:
        findings.append({"kind": "prediction-unclosed", "n": len(prediction_unclosed),
                         "ids": [e.get("id") for e in prediction_unclosed],
                         "why": "a --FIXED entry records a prediction_outcome that is not "
                                "verified (pending/refuted) — the close is not evidence-gated"})
    if bad_mode:
        findings.append({"kind": "bad-failure-mode", "n": len(bad_mode),
                         "ids": [e.get("id") for e in bad_mode],
                         "why": "failure_mode is outside the register's FIXED enum — the value "
                                "must be one of: " + ", ".join(FAILURE_MODES)})
    if grad:
        findings.append({"kind": "graduation-required", "n": len(grad),
                         "clusters": [g.get("cluster") for g in grad],
                         "why": "a failure CLASS recurred past the graduation threshold — answer "
                                "it with a DETERMINISTIC guard, not another LLM-handled instance"})
    for o in unverified:
        findings.append({"kind": "prediction-unverified", "id": o.get("id"),
                         "outcome": o.get("outcome"), "recorded": o.get("recorded"),
                         "why": "a later round judged this prediction %s but the entry "
                                "does not record it — the janitor stamps "
                                "prediction_outcome: from this read" % o.get("outcome")})
    for row in declared:
        findings.append({"kind": "reopened", "id": row["entry"].get("id"),
                         "repeat_of": row["repeat_of"].get("id"), "closed_on": row["closed_on"],
                         "why": "declared a repeat: the fix that closed the original did not hold"})
    if suspected:
        findings.append({"kind": "suspected-repeat", "n": len(suspected),
                         "why": "class keys overlap a closed entry — judge before fixing"})

    open_rows = [_row(e) for e in open_entries]
    closed_rows = [_row(e) for e in closed]
    rep = {
        "format": FORMAT,
        "counts": {"total": len(entries), "open": len(open_entries),
                   "fixed": sum(1 for e in closed if e.get("state") == "fixed"),
                   "obsolete": sum(1 for e in closed if e.get("state") == "obsolete"),
                   "unguarded": len(unguarded), "unpredicted": len(unpredicted)},
        # The `--strict` gate's full failure set (kept OUT of `counts` so the
        # shipped counts contract is unchanged).
        "strict": {"unguarded": len(unguarded), "unpredicted": len(unpredicted),
                   "pin_missing": len(pin_missing_entries),
                   "prediction_unclosed": len(prediction_unclosed),
                   "bad_failure_mode": len(bad_mode)},
        "open": open_rows,
        # Categories of the OPEN queue, counted: an `effectiveness`/`timing`
        # entry is an inefficiency, not a failure — parsed since day one but
        # never surfaced, so the janitor's read could not tell the two apart
        # (spec point 2, 2026-12-19).
        "open_by_category": {c: sum(1 for e in open_entries if e.get("category") == c)
                             for c in sorted({e.get("category") or "other"
                                              for e in open_entries})},
        "closed": closed_rows,
        "predictions": outcomes,
        "repeats": {"declared": [{"id": r["entry"].get("id"), "repeat_of": r["repeat_of"].get("id"),
                                  "closed_on": r["closed_on"], "seen_on": r["seen_on"]}
                                 for r in declared],
                    "suspected": [{"id": r["entry"].get("id"), "repeat_of": r["repeat_of"].get("id"),
                                   "similarity": r.get("similarity"), "closed_on": r["closed_on"],
                                   "seen_on": r["seen_on"]} for r in suspected]},
        "failure_modes": failure_mode_distribution({"open": open_rows, "closed": closed_rows}),
        "graduations": grad,
        "maintenance": maintenance_metrics(entries, active_sessions, maintenance_sessions),
        "rounds": rounds,
        "trend": trend,
        "findings": findings,
    }
    return rep


def render(rep):
    """The plain-text card: what is open, what came back, and whether the loop is winning."""
    counts = rep.get("counts") or {}
    lines = ["autodebug register — open %d | fixed %d | obsolete %d | unguarded %d | unpredicted %d"
             % (counts.get("open", 0), counts.get("fixed", 0), counts.get("obsolete", 0),
                counts.get("unguarded", 0), counts.get("unpredicted", 0)),
             "priority (severity x occurrences, highest first):"]
    if rep.get("open"):
        for r in rep["open"]:
            lines.append("  [%s %dx] %s — %s" % (r.get("severity"), r.get("occurrences"),
                                                 r.get("name"), str(r.get("symptom") or "")[:90]))
    else:
        lines.append("  (none — silence is the healthy state)")
    cats = rep.get("open_by_category") or {}
    if cats:
        lines.append("open by category: " + " | ".join(
            "%s %d" % (c, cats[c]) for c in sorted(cats)))
    modes = rep.get("failure_modes") or {}
    mode_counts = modes.get("counts") or {}
    if mode_counts:
        lines.append("failure modes: " + " | ".join(
            "%s %d" % (m, mode_counts[m]) for m in sorted(mode_counts)))
    dom = modes.get("dominant") or []
    if dom:
        lines.append("dominant failure modes: " + " | ".join(
            "%s (%d)" % (d.get("mode"), d.get("n")) for d in dom))
    rep_ = rep.get("repeats") or {}
    declared, suspected = rep_.get("declared") or [], rep_.get("suspected") or []
    lines.append("repeats: %d declared | %d suspected" % (len(declared), len(suspected)))
    for r in declared:
        lines.append("  DECLARED %s came back after %s closed on %s"
                     % (r.get("id"), r.get("repeat_of"), r.get("closed_on")))
    for r in suspected:
        lines.append("  suspected %s ~ %s (sim %s), closed %s"
                     % (r.get("id"), r.get("repeat_of"), r.get("similarity"), r.get("closed_on")))
    for r in rep.get("closed") or []:
        if r.get("pin"):
            guard = r["pin"]
        elif r.get("pin_exempt"):
            guard = "pin_exempt: " + str(r.get("pin_exempt"))
        else:
            guard = ("NO PIN — protocol violated" if r.get("state") == "fixed"
                     else "no guard required for an obsolete entry")
        lines.append("closed [%s] %s — %s" % (r.get("state"), r.get("name"), guard))
    for o in rep.get("predictions") or []:
        lines.append("  prediction %s: %s%s" % (
            o.get("id"), o.get("outcome"),
            (" (recorded: %s)" % o["recorded"]) if o.get("recorded") else ""))
    for r in rep.get("rounds") or []:
        lines.append("round %s: opened %d closed %d repeats %d"
                     % (r.get("day"), r.get("opened"), r.get("closed"), r.get("repeats")))
    trend = rep.get("trend") or {}
    if trend.get("verdict") == "not-enough-data":
        lines.append("trend: not-enough-data (%d day(s) with activity, %d needed) — a repeat is "
                     "the honest signal, not a green count" % (trend.get("days", 0),
                                                              trend.get("need", 0)))
    else:
        lines.append("trend: %s — repeats %s (first half) vs %s (second half) over %d day(s), "
                     "tiny sample" % (trend.get("verdict"), trend.get("repeats_first_half"),
                                      trend.get("repeats_second_half"), trend.get("days", 0)))
    maint = rep.get("maintenance") or {}
    mttc = maint.get("mttc_secs")
    share = maint.get("share")
    lines.append("maintenance: opened %d | closed %d | reopenings %d | mean-time-to-close %s"
                 % (maint.get("opened", 0), maint.get("closed", 0),
                    maint.get("reopenings", 0),
                    ("%.1fs (%d)" % (mttc, maint.get("mttc_n", 0)) if mttc is not None else "n/a")))
    if share is not None:
        lines.append("maintenance share of activity: %s (%s of %s active session(s))"
                     % (share, maint.get("maintenance_sessions"), maint.get("active_sessions")))
    grad = rep.get("graduations") or []
    if grad:
        lines.append("graduation required (%d cluster(s)): " % len(grad) + " | ".join(
            "%s x%d%s" % (g.get("cluster"), g.get("n"),
                          " (graduated)" if g.get("graduated") else "") for g in grad))
    strict = rep.get("strict") or {}
    kind_of = {"pin_missing": "pin-missing", "prediction_unclosed": "prediction-unclosed",
               "bad_failure_mode": "bad-failure-mode"}
    for field, label in (("pin_missing", "pins a test that does not exist"),
                         ("prediction_unclosed", "records an unverified prediction"),
                         ("bad_failure_mode", "failure_mode outside the enum")):
        if strict.get(field):
            ids = next((f.get("ids") for f in rep.get("findings") or []
                        if f.get("kind") == kind_of[field]), []) or []
            lines.append("closure: %d entry(ies) %s [%s]"
                         % (strict.get(field), label, ", ".join(str(i) for i in ids)))
    return "\n".join(lines)
