"""git analysis, review and compare helpers for one repository.

Extracted from `core/repogit.py` (2026-12-08) to keep repogit under the 3000-line
cohesion cap and to give the Source panel's analysis a home by ROLE: the persisted
per-repository analysis (`live_*`), the tolerant JSON/AI review readers and the prompt
builders. Self-contained (stdlib + `longrun.util.paths`); repogit imports the PUBLIC
names from here, so there is no private cross-module reach.
"""
from __future__ import annotations

import json
import os
import re
import time

# A review finding's severities, ordered (rank) — ONE truth for the readers.
SEVERITIES = ("critical", "warning", "suggestion")
# A model that over-reports is capped, never trusted blindly.
AI_REVIEW_MAX_FINDINGS = 80
# The persisted analysis is refused WHOLE above this size, never truncated.
LIVE_MAX_BYTES = 2 * 1024 * 1024


def _as_int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _live_file(repo):
    """The on-disk file that holds `repo`'s analysis — keyed by its realpath."""
    import hashlib
    from longrun.util import paths
    d = os.path.join(paths.DATA_DIR, "git_live")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    key = hashlib.sha1(os.path.realpath(str(repo or "")).encode("utf-8")).hexdigest()
    return os.path.join(d, key + ".json")

# Tombstones for deleted review passes: bounded, newest last.
DELETED_RUNS_MAX = 128


def _run_when(run):
    return _as_int(run.get("when"), -2) if isinstance(run, dict) else -2


def _tombstone_list(blob):
    """The `when` ids recorded as deleted in `blob` (ints, in order)."""
    raw = blob.get("deletedRuns") if isinstance(blob, dict) else None
    if not isinstance(raw, list):
        return []
    return [_as_int(w, -2) for w in raw]


def _merge_tombstones(*lists):
    """Union of tombstone lists, order-preserving, bounded to the newest."""
    out = []
    for lst in lists:
        for w in lst:
            if w not in out:
                out.append(w)
    return out[-DELETED_RUNS_MAX:]


def _drop_tombstoned_head(blob, runs, dead):
    """Null the head pass's full result when its run is tombstoned.

    `review` holds the FULL result of `reviewRuns[0]` (the newest pass);
    filtering the run but keeping the result would leave the deleted pass
    on the panel for any caller that saves without hydrating first.
    Mirrors the client filter (`_gitLiveFilterDeleted` in 20-git.js),
    reader state included — one definition of "the head pass is gone".
    """
    if runs and _run_when(runs[0]) in dead and blob.get("review") is not None:
        blob["review"] = None
        blob["plan"] = None
        blob["readPath"] = ""
        blob["viewed"] = {}
        blob["excluded"] = {}
        blob["reviewView"] = False


def live_save(repo, blob):
    """Persist the panel's analysis (review + comparison) for `repo`.

    Keyed by the repository's realpath, stored under the app data dir — so the SAME
    analysis is found from any browser or device that opens this repository. A blob
    that is not a JSON object, or that exceeds `LIVE_MAX_BYTES`, is refused WHOLE
    (never truncated, never a half-written file): the write is atomic (`os.replace`).

    Tombstone guard (2026-12-16): a whole-blob save from a STALE tab (old
    in-memory/localStorage stack) must not resurrect review passes already
    deleted server-side. The stored and incoming `deletedRuns` tombstones are
    unioned, incoming `reviewRuns` are filtered against them (a tombstoned
    head pass loses its full `review` result with its run), and an explicit
    clear (incoming `review` null AND `reviewRuns` empty while the stored blob
    still has runs — the `_gitLiveClear` signature) tombstones every stored
    `when`. Every other field rides through unchanged.
    """
    real = os.path.realpath(str(repo or ""))
    if not real or not os.path.isdir(real):
        return {"ok": False, "error": "unknown repository"}
    if not isinstance(blob, dict):
        return {"ok": False, "error": "the analysis must be a JSON object"}
    stored = live_load(real).get("blob")
    if isinstance(stored, dict):
        tombstones = _merge_tombstones(_tombstone_list(stored),
                                        _tombstone_list(blob))
        stored_runs = stored.get("reviewRuns")
        incoming_runs = blob.get("reviewRuns")
        if (blob.get("review") is None and isinstance(incoming_runs, list)
                and not incoming_runs and isinstance(stored_runs, list)
                and stored_runs):
            tombstones = _merge_tombstones(
                tombstones, [_run_when(r) for r in stored_runs])
        if tombstones:
            blob = dict(blob)
            if isinstance(incoming_runs, list):
                dead = set(tombstones)
                blob["reviewRuns"] = [r for r in incoming_runs
                                      if _run_when(r) not in dead]
                _drop_tombstoned_head(blob, incoming_runs, dead)
            blob["deletedRuns"] = tombstones
    elif _tombstone_list(blob):
        blob = dict(blob)
        tombstones = _merge_tombstones(_tombstone_list(blob))
        incoming_runs = blob.get("reviewRuns")
        if isinstance(incoming_runs, list):
            dead = set(tombstones)
            blob["reviewRuns"] = [r for r in incoming_runs
                                  if _run_when(r) not in dead]
            _drop_tombstoned_head(blob, incoming_runs, dead)
        blob["deletedRuns"] = tombstones
    try:
        body = json.dumps({"repo": real, "blob": blob}, ensure_ascii=False)
    except (TypeError, ValueError):
        return {"ok": False, "error": "the analysis is not serialisable"}
    if len(body.encode("utf-8")) > LIVE_MAX_BYTES:
        return {"ok": False, "too_large": True,
                "error": "the analysis exceeds %d bytes and was not stored" % LIVE_MAX_BYTES}
    path = _live_file(real)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.replace(tmp, path)
    except OSError as e:
        return {"ok": False, "error": "cannot write the analysis: %s" % e}
    return {"ok": True, "repo": real, "saved_at": _as_int(blob.get("saved_at"), 0)}

def live_load(repo):
    """The persisted analysis for `repo` — `{ok, repo, blob}`; `blob` is None when none."""
    real = os.path.realpath(str(repo or ""))
    if not real or not os.path.isdir(real):
        return {"ok": False, "error": "unknown repository"}
    path = _live_file(real)
    if not os.path.exists(path):
        return {"ok": True, "repo": real, "blob": None}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
    except (OSError, ValueError) as e:
        return {"ok": False, "repo": real, "error": "cannot read the analysis: %s" % e}
    blob = obj.get("blob") if isinstance(obj, dict) else None
    return {"ok": True, "repo": real, "blob": blob}

def live_clear(repo):
    """Drop the persisted analysis for `repo` — the server side of the panel's ✕.

    The clear does NOT delete the state file (2026-12-21): it leaves a
    TOMBSTONE-ONLY blob — `review`/`compare` null, `reviewRuns` empty, and
    `deletedRuns` carrying every `when` the stored blob ever held (its runs
    plus the tombstones it already carried), under a fresh `saved_at`.
    Deleting the file deleted the guard with the state: a stale surface
    (the phone's localStorage copy) hydrating against an EMPTY store had
    no tombstones to filter against and re-pushed the cleared passes —
    measured that night, the 16 Dec pass came back hours after its clear.
    A deletion must survive the deletion itself. `removed` still reports
    whether an analysis was stored; with nothing stored the clear is a
    no-op and no file is conjured.
    """
    real = os.path.realpath(str(repo or ""))
    if not real or not os.path.isdir(real):
        return {"ok": False, "error": "unknown repository"}
    path = _live_file(real)
    if not os.path.exists(path):
        return {"ok": True, "repo": real, "removed": False}
    stored = live_load(real).get("blob")
    tombstones = []
    if isinstance(stored, dict):
        runs = stored.get("reviewRuns")
        tombstones = _merge_tombstones(
            _tombstone_list(stored),
            [_run_when(r) for r in runs] if isinstance(runs, list) else [])
    blob = {"review": None, "compare": None, "reviewRuns": [],
            "deletedRuns": tombstones,
            "saved_at": int(time.time() * 1000)}
    try:
        body = json.dumps({"repo": real, "blob": blob}, ensure_ascii=False)
    except (TypeError, ValueError):
        return {"ok": False, "error": "the analysis is not serialisable"}
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.replace(tmp, path)
    except OSError as e:
        return {"ok": False, "error": "cannot clear the analysis: %s" % e}
    return {"ok": True, "repo": real, "removed": True}

def _live_mutate_runs(repo, fn):
    """Apply `fn` to the persisted blob's stacked AI review passes, atomically.

    The run-level spine behind the panel's per-pass delete and Clear-failed:
    load the blob, let `fn(runs)` answer `(kept_runs, info)` — or `(None, info)`
    when nothing may change (an honest miss) — then store the blob back through
    `live_save` with `saved_at` bumped, so another device hydrates the EDITED
    copy (it picks the newer of local/server). Every other blob field (review,
    compare, plan, marks) rides through untouched.
    """
    loaded = live_load(repo)
    if not loaded.get("ok"):
        return loaded
    blob = loaded.get("blob")
    if not isinstance(blob, dict):
        return {"ok": False, "missing": True,
                "error": "no persisted analysis for this repository"}
    runs = blob.get("reviewRuns")
    if not isinstance(runs, list):
        runs = []
    kept, info = fn(list(runs))
    if kept is None:
        return info
    kept_whens = [_run_when(r) for r in kept]
    removed = []
    for r in runs:
        w = _run_when(r)
        if w in kept_whens:
            kept_whens.remove(w)
        else:
            removed.append(w)
    blob = dict(blob)
    blob["reviewRuns"] = kept
    if removed:
        blob["deletedRuns"] = _merge_tombstones(_tombstone_list(blob), removed)
    blob["saved_at"] = int(time.time() * 1000)
    saved = live_save(repo, blob)
    if not saved.get("ok"):
        return saved
    out = {"ok": True, "repo": saved["repo"], "blob": blob}
    out.update(info)
    return out


def live_delete_run(repo, when):
    """Remove ONE stacked AI review pass, the one stacked with `when` (ms epoch).

    `when` is the pass's stable id: `gitReviewAI` stamps every run with
    `Date.now()` when it stacks it, and the panel renders that same value on
    the delete control. A `when` no stored pass carries is an honest miss
    (`ok` False, `missing` True — the route maps it to 404), never a silent
    success: the operator asked to delete something that is not there.
    """
    want = _as_int(when, -1)

    def fn(runs):
        kept = [r for r in runs
                if not (isinstance(r, dict) and _as_int(r.get("when"), -2) == want)]
        if len(kept) == len(runs):
            return None, {"ok": False, "missing": True,
                          "error": "no such review pass"}
        return kept, {"removed": 1, "runs": len(kept)}

    return _live_mutate_runs(repo, fn)


def live_clear_failed_runs(repo):
    """Remove EVERY stacked AI review pass that carries an `ai_error`.

    The 401-era passes the operator could never get rid of (2026-12-16: seven
    frozen `HTTP Error 401` rows under one good review). Succeeded passes —
    and any non-dict row, which is not ours to judge — stay, in order. The
    answer reports how many went and how many remain.
    """
    def fn(runs):
        kept = [r for r in runs
                if not (isinstance(r, dict) and str(r.get("ai_error") or "").strip())]
        return kept, {"removed": len(runs) - len(kept), "runs": len(kept)}

    return _live_mutate_runs(repo, fn)


def as_messages(instructions):
    """Normalise review instructions to a list of non-empty MESSAGES.

    GitLens' instructions box is multi-line and the operator may write SEVERAL
    directives ("focus on security", "ignore formatting", "check error handling"):
    each non-empty line is one message, or the caller may pass an explicit list.
    Every message is capped so a pathological paste cannot blow the prompt.
    """
    if not instructions:
        return []
    if isinstance(instructions, (list, tuple)):
        out = []
        for m in instructions:
            s = str(m or "").strip()
            if s:
                out.append(s[:1000])
        return out[:20]
    text = str(instructions)
    parts = [p.strip() for p in text.splitlines() if p.strip()]
    if not parts and text.strip():
        parts = [text.strip()]
    return [p[:1000] for p in parts][:20]

def messages_block(instructions, header):
    """The `lines` contribution that lists every operator message, numbered."""
    msgs = as_messages(instructions)
    if not msgs:
        return []
    out = ["", header]
    for i, m in enumerate(msgs, 1):
        out.append("%d. %s" % (i, m))
    return out

def extract_json(text):
    """The JSON object inside a model answer, or `None`.

    Tolerant on purpose: the model may wrap the JSON in a code fence or add a
    sentence around it, so the object is cut from the first `{` to the last `}`.
    A malformed answer is DATA (`None`), never an exception. ONE reader for every
    model answer Longrun parses (the review, the reading plan, the comparison).
    """
    if not text:
        return None
    t = str(text).strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        obj = json.loads(t[i:j + 1])
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None

def findings_from_json(obj, with_dropped=False):
    """`(overview, focus_areas)` from a parsed object, or `(None, None)`.

    A finding with an unknown severity or an empty message is DROPPED, never
    trusted — a model that over-reports is bounded by `AI_REVIEW_MAX_FINDINGS`.
    With `with_dropped=True` returns `(overview, focus_areas, dropped)` where
    `dropped` counts the VALID findings the cap discarded, so a caller can
    DECLARE the drop instead of silently throwing the LLM's extra work away
    (2026-12-16, operator: limit must never silently discard what the LLM did).
    """
    if not isinstance(obj, dict):
        return (None, None, 0) if with_dropped else (None, None)
    overview = obj.get("overview")
    overview = overview.strip() if isinstance(overview, str) else ""
    areas, count, dropped = [], 0, 0
    for a in (obj.get("focus_areas") or []):
        if not isinstance(a, dict):
            continue
        name = (str(a.get("name") or "").strip() or "Findings")[:80]
        finds = []
        for f in (a.get("findings") or []):
            if not isinstance(f, dict):
                continue
            sev = str(f.get("severity") or "").strip().lower()
            msg = str(f.get("message") or "").strip()
            if sev not in SEVERITIES or not msg:
                continue
            if count >= AI_REVIEW_MAX_FINDINGS:
                dropped += 1
                continue
            finds.append({"severity": sev, "path": str(f.get("path") or "").strip()[:400],
                          "line": _as_int(f.get("line"), 0), "message": msg[:400],
                          "suggestion": str(f.get("suggestion") or "").strip()[:400],
                          "snippet": str(f.get("snippet") or "").strip()[:200],
                          "focus": name})
            count += 1
        if finds:
            areas.append({"name": name, "findings": finds})
    if with_dropped:
        return overview, areas, dropped
    return overview, areas

def parse_ai_review(text):
    """`(overview, focus_areas)` from a model answer, or `(None, None)`.

    Tolerant on purpose: a code fence or a sentence around the JSON is ignored
    (see `extract_json`). A malformed answer is DATA (`None`), never an exception —
    the rule findings still stand and the panel says the AI pass could not be read.
    """
    return findings_from_json(extract_json(text))

def ask_reviewer(system, user, model=None, timeout=180):
    """ONE `reviewer`-role call that must answer a JSON object.

    Returns `(obj_or_None, model_used, error)`. The `reviewer` tier is a REASONING
    model, so the call is given the router's FULL output ceiling (a low cap let it
    spend the whole budget on reasoning and emit no JSON — measured 3/4 calls on a
    large selection, 2026-12-04). An answer that does not parse is retried ONCE with
    a stricter nudge; a second miss is DATA (`error`), never a hidden re-run loop.
    Shared by the review reader and the comparison reader so ONE seam owns the call.
    """
    from longrun.util import improve  # lazy: the rule/diff paths never import the model
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
    _nudge = {"role": "user", "content":
              "Your previous reply was not valid JSON. Reply with ONLY the JSON "
              "object described in the system message — no prose, no code fences."}
    obj, used, err = None, "", ""
    for attempt in (0, 1):
        try:
            msgs = messages + ([_nudge] if attempt else [])
            answer, used = improve.single_shot(msgs, model=model, role="reviewer",
                                               timeout=timeout, max_tokens=16000)
        except Exception as exc:  # noqa: BLE001 — a model miss must not hide the rule findings
            return None, used, "%s: %s" % (type(exc).__name__, str(exc)[:200])
        obj = extract_json(answer)
        if obj is not None:
            return obj, used, ""
        err = "the reviewer did not return parseable findings"
    return None, used, err

def parse_ai_orient(text, paths):
    """`(overview, groups, unplaced)` from a model answer, or `(None, None, None)`.

    Tolerant like `parse_ai_review`: a code fence or prose around the JSON is
    ignored (see `extract_json`), and every file must name a REAL path from the
    review. A duplicate or invented path is dropped; every path the plan did not
    place lands in `unplaced`, so the panel can show it under "Not in the plan"
    instead of silently losing a file.
    """
    return orient_from_json(extract_json(text), paths)

def orient_from_json(obj, paths):
    """`(overview, groups, unplaced)` from a parsed object, or `(None, None, None)`."""
    if not isinstance(obj, dict):
        return None, None, None
    overview = obj.get("overview")
    overview = overview.strip() if isinstance(overview, str) else ""
    allowed, seen, groups = list(paths or []), set(), []
    aset = set(allowed)
    for g in (obj.get("groups") or []):
        if not isinstance(g, dict):
            continue
        name = (str(g.get("name") or "").strip() or "Reading group")[:80]
        summary = str(g.get("summary") or "").strip()[:300]
        files = []
        for x in (g.get("files") or []):
            if not isinstance(x, dict):
                continue
            p = str(x.get("path") or "").strip()
            if p not in aset or p in seen:
                continue
            seen.add(p)
            files.append({"path": p, "note": str(x.get("note") or "").strip()[:240]})
        if files:
            groups.append({"name": name, "summary": summary, "files": files})
    return overview, groups, [p for p in allowed if p not in seen]

def compare_prompt(cmp, instructions):
    """The user message: the refs vs base, then every pair with its differing files."""
    lines = ["Compare these refs.", "", "Base: " + (str(cmp.get("base") or "") or "(none)")]
    lines += ["", "Refs (ahead/behind vs base):"]
    for r in (cmp.get("refs") or []):
        a, b = r.get("ahead"), r.get("behind")
        lines.append("- %s (%s) ahead=%s behind=%s"
                     % (r.get("ref", ""), r.get("short", ""),
                        "?" if a is None else a, "?" if b is None else b))
    if cmp.get("unknown"):
        lines.append("Unknown refs (not found): " + ", ".join(cmp["unknown"]))
    for p in (cmp.get("pairs") or []):
        ahead, behind = p.get("ahead"), p.get("behind")
        lines += ["", "Pair %s ↔ %s: %s ahead, %s behind"
                  % (p.get("a", ""), p.get("b", ""),
                     "?" if ahead is None else ahead,
                     "?" if behind is None else behind)]
        if p.get("same"):
            lines.append("  identical — the two refs point at the same commit")
            continue
        lines.append("  files differing:")
        for f in (p.get("files") or [])[:200]:
            lines.append("  - [%s] %s (+%d/-%d)" % (f.get("status", "M"), f.get("path", ""),
                                                    f.get("add", 0), f.get("del", 0)))
        if p.get("truncated"):
            lines.append("  … (file list truncated)")
    lines += messages_block(
        instructions,
        "Extra instructions from the operator — apply EVERY one of these:")
    return "\n".join(lines)
