#!/usr/bin/env python3
"""docreview — the live half of the doc-revision mechanism.

The verdict logic is pure and lives in `harness/checks/doc_review.py`; THIS
module is the one owner of the live side, imported by the running app
(`core/diagnostics.py`, the drift card) and by the CLI adapters
(`scripts/doc_review.py`, `scripts/arch_inventory.py`):

* read `config/docs.yaml` (`doc_review.*`) — the ONE home of the review
  perimeter, the doc-specific drift threshold, the register path and the
  Doc Keeper's cadence (never a literal in code);
* read/append the review register (`docs/reviews.jsonl`), the evidence that
  makes a freshness date honest;
* measure the drift from the commit graph, in ONE `git rev-list` call;
* `stamp_set()` — the honest restamp: a generated file advances freely, every
  other file advances ONLY on a register entry covering the new commit, and a
  refusal is returned by NAME (never a silent skip).

Nothing here restamps blindly: the old `restamp_set` rewrote the whole set with
today's date on a run where the content was neither regenerated nor re-read
(operator, 2026-12-31).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import time

from longrun.harness import doc_review as _check

#: Reads a stamp (commit + date) — the same shape `arch_staleness` parses.
STAMP_RE = re.compile(r"arch-stamp:\s*commit=([0-9a-fA-F]+)\s+date=(\d{4}-\d{2}-\d{2})")
#: Rewrites whatever stamp line is there, so a stale one is replaced, not doubled.
STAMP_ANY_RE = re.compile(r"arch-stamp:\s*commit=[0-9a-fA-F]+\s+date=\d{4}-\d{2}-\d{2}")
#: The stamp COMMENT itself (never a prose mention of `arch-stamp`), used to
#: heal a comment that landed above the document's declaration.
_STAMP_COMMENT_RE = re.compile(r"<!--\s*arch-stamp:.*?-->", re.S)
_ENTRY_KEYS = ("ts", "date", "file", "from_commit", "to_commit", "outcome", "note", "by")
#: The outcomes a register entry may carry — the checker's OWN list, re-exported
#: so the CLI's `--outcome` choices can never drift from what the audit accepts.
OUTCOMES = _check.OUTCOMES


# ------------------------------------------------------------------ config --
def docs_overlay_path(repo):
    """The sparse `docs.local.yaml` beside the SHIPPED config — ONE expression.

    2027-01-01: the settings form writes this file and THIS module reads it, so
    the path is derived here once (settings.DOCS_OVERLAY uses the same call) —
    two derivations would let a save land where the checker never looks.
    """
    from longrun.util import paths as _paths
    return _paths.config_overlay_path(os.path.join(repo, "config"),
                                      "docs.local.yaml")


def raw_config(repo):
    """The RAW merged `doc_review` block — the shape the settings form edits.

    `load_config` is the CHECKER's normalised view (threshold/register/cron/...);
    the form's field paths are the FILE's own (`doc_review.threshold_commits`), so
    it must read the document, never the flattened verdict.
    """
    return (_docs_doc(repo) or {}).get("doc_review") or {}


def _docs_doc(repo):
    """Shipped `config/docs.yaml`, overlaid by the WebUI's sparse `docs.local.yaml`.

    2027-01-01: the doc-review contract became a SETTINGS FORM (Settings ▸
    Harness ▸ Document review), and every other settings form writes a sparse
    overlay beside the shipped file so its comments stay. A save that the
    checker never reads would be the exact "saved but not applied" defect, so
    the overlay is merged HERE — one reader, one shape.
    """
    import yaml
    try:
        with open(os.path.join(repo, "config", "docs.yaml"), encoding="utf-8") as f:
            base = yaml.safe_load(f) or {}
    except Exception:  # noqa: BLE001 — an unreadable base must NOT discard the overlay
        base = {}
    try:
        over_path = docs_overlay_path(repo)
        with open(over_path, encoding="utf-8") as f:
            over = yaml.safe_load(f) or {}
    except Exception:  # noqa: BLE001 — no overlay yet is the shipped document
        over = {}
    if not isinstance(base, dict):
        base = {}
    if isinstance(over, dict):
        for k, v in over.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                merged = dict(base[k])
                merged.update(v)
                base[k] = merged
            else:
                base[k] = v
    return base


def _yaml_cfg(repo, key):
    try:
        return (_docs_doc(repo) or {}).get(key) or {}
    except Exception:  # noqa: BLE001 — an unreadable config never widens the perimeter
        return {}


def load_config(repo):
    """The review contract: threshold, register, cadence, perimeter, exclusions.

    Every value is a config leaf. The defaults here match the ones
    `config/docs.yaml` ships, so a clone whose config lacks the section still
    reviews honestly instead of restamping blindly.
    """
    dr = _yaml_cfg(repo, "doc_review")
    arch = _yaml_cfg(repo, "arch_staleness")
    stamped = [str(p) for p in (arch.get("files") or []) if str(p).strip()]
    files = [str(p) for p in (dr.get("files") or []) if str(p).strip()] or list(stamped)
    for p in stamped:                 # a stamped file is always part of the perimeter
        if p not in files:
            files.append(p)
    try:
        threshold = int(dr.get("threshold_commits", _check.DEFAULT_THRESHOLD))
    except (TypeError, ValueError):
        threshold = _check.DEFAULT_THRESHOLD
    excluded = []
    for row in (dr.get("excluded") or []):
        if isinstance(row, dict):
            excluded.append({"path": str(row.get("path") or ""),
                             "why": str(row.get("why") or "")})
        elif str(row).strip():
            excluded.append({"path": str(row).strip(), "why": ""})
    return {"threshold": threshold,
            "register": str(dr.get("register") or "docs/reviews.jsonl"),
            "cron": str(dr.get("cron") or "30 4 * * *"),
            "generated": [str(p) for p in (dr.get("generated") or []) if str(p).strip()],
            "files": files, "stamped": stamped, "excluded": excluded}


def register_path(repo):
    return os.path.join(repo, load_config(repo)["register"])


# ---------------------------------------------------------------- register --
def read_register(repo):
    """(records, bad_line_numbers) — the durable review register, as written."""
    try:
        with open(register_path(repo), encoding="utf-8") as f:
            return _check.parse_records(f.read())
    except OSError:
        return [], []


def make_entry(path, from_commit, to_commit, outcome, note="", by="doc-keeper",
               date=None):
    """One register row; raises ValueError on a malformed claim."""
    p = str(path or "").strip()
    if not p:
        raise ValueError("file required")
    out = str(outcome or "").strip().lower()
    if out not in _check.OUTCOMES:
        raise ValueError("outcome must be one of %s" % ", ".join(_check.OUTCOMES))
    to = str(to_commit or "").strip()
    if not to:
        raise ValueError("to_commit required (the commit the file was reviewed AT)")
    if out == "deferred" and not str(note or "").strip():
        raise ValueError("a deferred review needs its reason in note")
    return {"ts": round(time.time(), 3), "date": str(date or datetime.date.today().isoformat()),
            "file": p, "from_commit": str(from_commit or "").strip(), "to_commit": to,
            "outcome": out, "note": str(note or "").strip()[:400],
            "by": str(by or "doc-keeper").strip()[:60]}


def append_entry(repo, entry):
    """Append one validated row to the register; returns it.

    The perimeter is enforced HERE (config `doc_review.files`): a review of a
    file nobody owns would make the new row look like coverage.
    """
    cfg = load_config(repo)
    if entry["file"] not in cfg["files"]:
        raise ValueError("%s is not in the review perimeter (config/docs.yaml "
                         "doc_review.files) — add it there first" % entry["file"])
    path = register_path(repo)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({k: entry[k] for k in _ENTRY_KEYS if k in entry},
                           ensure_ascii=False) + "\n")
    return entry


# ------------------------------------------------------------------- state --
def git(repo, args, timeout=30):
    import subprocess
    try:
        p = subprocess.run(["git"] + list(args), cwd=repo, capture_output=True,
                           text=True, timeout=timeout)
    except Exception:  # noqa: BLE001 — an unmeasurable distance is not a crash
        return ""
    return p.stdout.strip() if p.returncode == 0 else ""


def head_commit(repo):
    return git(repo, ["rev-parse", "--short", "HEAD"])


def commits_map(repo, bases):
    """{path: distance} — commits past the base that TOUCH the perimeter.

    `bases` maps each document to the commit its drift is measured FROM.
    The distance is how many commits in `base..HEAD` touch ANY file in
    `bases` (the review perimeter), NOT the raw commit count: a Doc
    Keeper round merged while other sessions land merges that never
    touch the perimeter used to read `stale` the moment it landed
    (autodebug 20270101-0450 — stamp 15 behind, threshold 10, within
    minutes of every merge). Counting only perimeter-touching commits
    keeps the check honest — a doc outgrown by perimeter churn still
    goes stale — without punishing a round for unrelated trunk traffic.

    One `git rev-list HEAD` decides measurability (a base not on HEAD's
    history maps to None — "unmeasurable", never a silent 0); then one
    `git rev-list --count <base>..HEAD -- <perimeter>` per DISTINCT base
    (usually one or two) counts the touching commits. The diagnostics
    surface asks for the whole perimeter on every collect, so the
    per-file form would spawn a process per file; per-distinct-base
    keeps it to a handful.
    """
    out = {p: None for p in bases}
    wanted = [b for b in dict.fromkeys(bases.values()) if b]
    if not wanted:
        return out
    lst = git(repo, ["rev-list", "HEAD"], timeout=60).split()
    if not lst:
        return out
    # Generated files are restamped on EVERY merge (arch_inventory), so a
    # commit touching only them is trunk traffic, not perimeter churn —
    # counting them would reintroduce the stale-at-merge defect.
    try:
        _gen = set(load_config(repo).get("generated") or [])
    except Exception:  # noqa: BLE001 — config unreadable: count as before
        _gen = set()
    perimeter = [p for p in bases if p and p not in _gen]
    counted = {}
    for path, base in bases.items():
        if not base:
            continue
        idx = next((i for i, sha in enumerate(lst)
                    if _check.same_commit(sha, base)), None)
        if idx is None:
            continue
        if base not in counted:
            raw = git(repo, ["rev-list", "--count", "%s..HEAD" % base,
                             "--"] + perimeter, timeout=60)
            try:
                counted[base] = int(raw)
            except (TypeError, ValueError):
                counted[base] = None
        out[path] = counted[base]
    return out


def stamp_of(text):
    m = STAMP_RE.search(text or "")
    return (m.group(1), m.group(2)) if m else ("", "")


def read_text(path):
    """The file's text, or None when it does not exist (never raises)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def collect(repo):
    """The audit doc (plain data) for the pure checker. Nothing is written."""
    cfg = load_config(repo)
    stamped, generated = set(cfg["stamped"]), set(cfg["generated"])
    records, bad = read_register(repo)
    reviews = {}
    for rec in records:
        reviews[str(rec.get("file") or "")] = rec      # append-only: last one wins
    files, bases = [], {}
    for rel in cfg["files"]:
        text = read_text(os.path.join(repo, rel))
        commit, date = stamp_of(text or "")
        is_gen = rel in generated
        files.append({"path": rel, "stamped": rel in stamped, "generated": is_gen,
                      "stamp_commit": commit, "stamp_date": date})
        rec = reviews.get(rel) or {}
        bases[rel] = ("" if is_gen
                      else commit if rel in stamped else str(rec.get("to_commit") or ""))
    return {"threshold": cfg["threshold"], "files": files,
            "commits_since": commits_map(repo, bases), "reviews": reviews,
            "records": records, "register_bad": len(bad)}


def status(repo):
    """The audit verdict plus what it was read from (the CLI/diagnostics view)."""
    cfg = load_config(repo)
    out = _check.audit(collect(repo))
    out["head"] = head_commit(repo)
    out["register"] = cfg["register"]
    out["generated"] = cfg["generated"]
    out["excluded"] = cfg["excluded"]
    return out


# ---------------------------------------------------------------- stamping --
def stamp_set(repo, stamp, date):
    """Advance the stamps HONESTLY. Returns {"stamped": [...], "refused": [...]}.

    A generated file is rewritten from the tree, so it advances freely. Every
    other stamped file needs a register entry covering `stamp`: without one it
    is left alone and named in `refused`, which the caller prints. That refusal
    is the point — the date on a document means "the content was REVISED
    against the code at this commit", and nothing may fake it.
    """
    cfg = load_config(repo)
    wanted = set(cfg["stamped"]) | set(cfg["generated"])
    records, _bad = read_register(repo)
    line = "arch-stamp: commit=%s date=%s" % (stamp, date)
    stamped, refused = [], []
    for rel in cfg["files"]:
        if rel not in wanted:
            continue                    # perimeter-only files carry no stamp
        path = os.path.join(repo, rel)
        text = read_text(path)
        if text is None:
            continue
        allowed, why = _check.stamp_allowed(rel, stamp, records,
                                           generated=rel in cfg["generated"])
        if not allowed:
            refused.append({"path": rel, "reason": why})
            continue
        new, n = STAMP_ANY_RE.subn(line, text, count=1)
        if not n:
            # Every file in the set carries a stamp; one a generator dropped (an
            # Archify deliver, measured 2026-12-27) is healed here instead of
            # being left `missing-stamp`: after the prolog (`<?xml …?>` or
            # `<!DOCTYPE html>`), else at the very top (MD/JSON).
            comment = "<!-- %s -->" % line
            cut = _prolog_end(text)
            new = text[:cut] + comment + "\n" + text[cut:]
        else:
            new = _stamp_after_prolog(new, rel)
        if new != text:
            _write_atomic(path, new)
            stamped.append(rel)
    return {"stamped": stamped, "refused": refused}


def _decl_end_at(text, i):
    """Index just past the declaration that starts at `i`, else -1.

    A declaration is `<?xml …?>` or `<!DOCTYPE …>`; the match is
    case-insensitive and quote-aware, and it spans newlines because a real XML
    declaration may wrap. A `<!DOCTYPE html [ … ]>` internal subset is skipped
    as a unit so a `>` quoted inside it never ends the declaration early.
    """
    low = text[i:i + 14].lower()
    if low.startswith("<?xml"):
        return _scan_decl(text, i, "?>", None)
    if low.startswith("<!doctype"):
        return _scan_decl(text, i, ">", ("[", "]"))
    return -1


def _scan_decl(text, i, terminator, brackets):
    """Index just past `terminator`, skipping quoted runs (and a [ … ] subset)."""
    quote = None
    depth = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif brackets and ch == brackets[0]:
            depth += 1
        elif brackets and ch == brackets[1] and depth:
            depth -= 1
        elif not depth and text.startswith(terminator, i):
            return i + len(terminator)
        i += 1
    return -1


def _prolog_end(text):
    """Index just past the declaration a comment must FOLLOW, else 0.

    An XML declaration must be the FIRST thing in the document: a comment put
    above `<?xml …?>` makes the file unrenderable (Chrome refuses the SVG with
    "XML declaration allowed only at the start of the document") — measured
    2026-12-31 on `docs/diagrams/architecture.svg`, autodebug entry
    20261231-1905. `<!DOCTYPE html>` is the same rule for HTML.

    The index is a LINE START after the declaration, so the comment lands on
    its own line; a one-line document with no newline is appended to instead of
    returning 0 (that 0 was the original bug: the comment went back above the
    declaration). A leading BOM and a lowercase declaration are recognised.
    """
    start = 1 if text[:1] == "\ufeff" else 0
    end = _decl_end_at(text, start)
    if end == -1:
        return 0
    nl = text.find("\n", end)
    if nl == -1:
        return len(text)          # single-line file: append AFTER the prolog
    if text[end:nl].strip():
        return end                # the declaration shares its line with content
    return nl + 1


def _find_decl(text, start=0):
    """(index, end) of the FIRST declaration at or after `start`, else None."""
    low = text.lower()
    best = None
    for token in ("<?xml", "<!doctype"):
        k = low.find(token, start)
        while k != -1:
            end = _decl_end_at(text, k)
            if end != -1:
                if best is None or k < best[0]:
                    best = (k, end)
                break
            k = low.find(token, k + 1)
    return best


def _may_carry_decl(rel, text):
    """True when a declaration found deeper in `text` may be a real prolog.

    Only files whose prolog can legally carry one (.svg/.html/.htm/.xml) —
    or text that already opens with a declaration at offset 0 — may have a
    declaration hoisted. A Markdown/text body that merely DOCUMENTS a
    declaration in prose (autodebug 20270101-0205: docs/ARCHITECTURE.md)
    must never lose that literal to the top of the file.
    """
    ext = os.path.splitext(os.path.basename(rel or ""))[1].lower().lstrip(".")
    if ext in ("svg", "html", "htm", "xhtml", "xml"):
        return True
    start = 1 if text[:1] == "\ufeff" else 0
    return _decl_end_at(text, start) != -1


def _stamp_after_prolog(text, rel=""):
    """Restore the declaration to the top and put the stamp right after it.

    A re-stamp rewrites the stamp text IN PLACE, so a file whose comment was
    written before `<?xml …?>` stayed broken on every later restamp; this heals
    that placement instead of only guarding new insertions. Only the real stamp
    COMMENT is matched (never a prose mention), and — for files that may carry
    a prolog (`_may_carry_decl`) — the declaration is searched for anywhere in
    the file rather than over a fixed window of lines. Any other comment that
    preceded the declaration is kept, after the stamp.
    """
    m = _STAMP_COMMENT_RE.search(text)
    if not m:
        return text
    bom = "\ufeff" if text[:1] == "\ufeff" else ""
    if _decl_end_at(text, len(bom)) != -1:
        return text               # the declaration already opens the file
    if not _may_carry_decl(rel, text):
        return text               # a prose example is not a prolog: never hoist it
    pos = _find_decl(text, m.end())
    if pos is None:
        return text               # no declaration at all: nothing to heal
    i, end = pos
    decl = text[i:end]
    rest = (text[:m.start()] + text[m.end():i] + text[end:]).lstrip("\n")
    return bom + decl + "\n" + m.group(0) + "\n" + rest


def _write_atomic(path, text):
    tmp = path + ".tmp-docreview"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
