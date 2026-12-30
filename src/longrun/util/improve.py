#!/usr/bin/env python3
"""Self-improvement routing (JAG-128B).

Golden rule (frontier pattern): the agent writes FREELY only to memory;
the RULES (project/global) are written by the human -> the agent at most PROPOSES;
the harness CODE is out of scope.
"""
import time
import os
import re
import json
import uuid
import contextlib
import hashlib

from longrun.util import tracing
from longrun.util.fswrite import write_json
from longrun.util.paths import (REPO_ROOT as REPO, PROPOSALS_DIR,
                                IMPROVEMENT_DIR)
# JAG-447: derive from the env-overridable data home (paths.py), so tests run
# against a scratch dir and never pollute the live data/.
# Round 13: the location has ONE owner (`paths.PROPOSALS_DIR`, overridable by
# `LONGRUN_PROPOSALS_DIR`) because the write gate now denies the same path.
PROPOSAL_DIR = PROPOSALS_DIR
# Machine-mined skill DRAFTS (selfevolve stage 1/2). Modules patch DRAFT_DIR in
# tests; one owner for the location so a draft cannot be written in one place and
# looked for in another.
DRAFT_DIR = os.path.join(PROPOSAL_DIR, "skills")

# AHE prediction gate (2026-12-25, arXiv:2604.25850): a SELF-EDIT proposal from
# the automated paths (the evolve optimizer, the autodebug janitor) is admitted
# only with a FALSIFIABLE prediction — the failures it expects to fix and the
# regressions it expects not to cause — recorded in `experiment.prediction`.
# `propose` stamps `prediction_gate` on those records; `decide(approve)`
# refuses a stamped record that carries no prediction. Records written before
# the gate carry no stamp and are grandfathered: the gate binds NEW admissions
# only, never the decided history.
PREDICTION_GATE_SCOPES = ("registry", "skill", "prompt")
PREDICTION_GATE_ORIGINS = ("optimizer", "janitor")
# The ONE prompt file a `prompt` proposal may edit, by exact anchor. A module
# attribute (like DRAFT_DIR) so a test can point it at a scratch copy instead
# of the live policy text.
PROMPT_PATH = os.path.join(REPO, "src", "longrun", "agent", "prompts.py")

# scope -> write mode allowed to the agent
AGENT_WRITE = {
    "memory": "auto",       # data/memory/**  -> free write (silent)
    "skill": "propose",     # skills/**       -> proposal, threshold
    "project": "propose",   # <workspace>/.longrun/rules/Project_rules.md -> PROPOSAL only
    "global": "propose",    # <config>/Global_rules.md (~/.longrun/config) -> PROPOSAL only
    "matrix": "propose",    # src/Matrix/** + matrix runtime -> PROPOSAL only (verified bundle)
    "prompt": "propose",    # src/longrun/agent/prompts.py -> PROPOSAL only (exact-anchor delta)
    "code": "forbidden",    # longrun/*.py -> out of scope
}

# JAG-447: WHERE a self-improvement artifact came from — the segregation key.
# Every improvement product (proposal, mined skill, ledger entry) and every
# memory record carries one of these, so auto-generated knowledge is never
# mixed with what the user actually said.
ORIGINS = ("user", "agent", "reflect", "mining", "harness", "matrix", "optimizer")

_TOOLCALL_THRESHOLD = 5

# JAG-447: the significance gate. A turn must be *worth learning from* — this is
# the Generative-Agents "importance" idea, computed deterministically (never by
# the model, which would inflate its own reward). Below the threshold the turn
# is recorded in the ledger but no lesson is distilled.
IMPORTANCE_THRESHOLD = 5

#: 2026-12-10: the draft store held 192 entries against 2 archived skills. Mining
#: adds material on every high-signal turn and nothing drained it, so the operator
#: got a backlog nobody can read. Above the cap `mine_once` writes no new draft and
#: records why: the loop slows down instead of piling up. The store's exit is
#: `improve.discard`, so the cap is a brake, not a dead end.
DRAFT_CAP = 200

# JAG-447: the audit ledger — an append-only changelog of everything the
# self-improvement loop did on its own (proposals opened, memories distilled,
# skills mined, proposals decided). It is the answer to "what changed, and was
# it the harness or me?". Bounded so it never grows without limit.
#
# Round 14: "append-only" was a CONVENTION, not a property. Measured live on
# 2026-11-18: the file sat at exactly LEDGER_MAX, so `_trim_ledger` REWROTE it in
# place on every append; no row carried a link to its predecessor; and all five
# write routes to it (`shell >>`, `truncate`, `python -c`, `fs.write`, `fs.edit`)
# classified `auto` — the agent the ledger records could rewrite its own record.
# Every row now carries `seq` / `prev` / `hash`, so a retroactive edit, a deletion
# in the middle, a reordering or a truncation is DETECTABLE (`verify_ledger`).
# The design is the tamper-evident verdict log of arXiv 2606.24322 (M4): an O(1)
# append that is one hash over the previous head, no model call. Honest limit,
# from arXiv 2609.30266: a chain proves the rows that ARE there were not altered;
# it cannot prove that every action was written down before it happened.
LEDGER_PATH = os.path.join(IMPROVEMENT_DIR, "ledger.jsonl")
# The chain HEAD: what the oldest row in the bounded window links back to. This is
# what makes EVICTION distinguishable from DELETION — without it, "the first 300
# rows are gone" and "the first 300 rows fell off the cap" look identical.
LEDGER_HEAD_PATH = os.path.join(IMPROVEMENT_DIR, "ledger.head.json")
LEDGER_MAX = 500
# The genesis link of a chain with no evicted rows (the standard all-zero root).
LEDGER_GENESIS = "0" * 64


def _ledger_canon(row):
    """Canonical bytes of one row: the exact form the digest is taken over."""
    body = {k: v for k, v in row.items() if k != "hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def _ledger_hash(row):
    """sha256 over the canonical row — which INCLUDES `prev`, so the link binds."""
    return hashlib.sha256(_ledger_canon(row).encode("utf-8")).hexdigest()


@contextlib.contextmanager
def _ledger_lock():
    """Serialize read-tail -> append -> trim across processes.

    An append needs the previous row, so it is a read-modify-write; the service, a
    CLI and a test can otherwise interleave and fork the chain into two links that
    both claim the same predecessor.
    """
    try:
        os.makedirs(os.path.dirname(LEDGER_PATH), exist_ok=True)
        fh = open(LEDGER_PATH + ".lock", "a+", encoding="utf-8")
    except OSError:
        yield
        return
    try:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except Exception:  # noqa: BLE001 — a platform without flock still appends
            pass
        yield
    finally:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except Exception:  # noqa: BLE001
            pass
        try:
            fh.close()
        except OSError:
            pass


def _ledger_rows():
    """[(row | None, raw_line)] in file order; a non-JSON line reads as None."""
    try:
        with open(LEDGER_PATH, encoding="utf-8") as f:
            raw = f.readlines()
    except OSError:
        return []
    out = []
    for line in raw:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        out.append((row if isinstance(row, dict) else None, line))
    return out


def _ledger_text(rows):
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def _write_atomic(path, text):
    """Write beside the file and rename: a reader never sees half a ledger."""
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _ledger_head():
    """The ANCHOR: what the window links back to, and how far the chain got.

    `seq`/`hash` name the last EVICTED row (what the oldest row in the window must
    link back to); `last_seq`/`last_hash` name the newest row written. The anchor is
    what makes eviction, deletion and truncation distinguishable at all: without
    `last_seq`, dropping rows from the END of the window leaves a perfectly valid
    chain (measured 2026-11-18).
    """
    try:
        with open(LEDGER_HEAD_PATH, encoding="utf-8") as f:
            head = json.load(f)
        if isinstance(head, dict) and isinstance(head.get("hash"), str):
            return {"seq": int(head.get("seq") or 0), "hash": head["hash"],
                    "evicted": int(head.get("evicted") or 0),
                    "last_seq": int(head.get("last_seq") or 0),
                    "last_hash": str(head.get("last_hash") or LEDGER_GENESIS)}
    except (OSError, ValueError, TypeError):
        pass
    return {"seq": 0, "hash": LEDGER_GENESIS, "evicted": 0,
            "last_seq": 0, "last_hash": LEDGER_GENESIS}


def _chain(raw_rows):
    """Re-seal rows written before the chain existed. Returns (rows, migrated).

    `raw_rows` is the (row|None, line) list from `_ledger_rows`. The 500 rows
    already on disk carried no link, so they are chained once, in place, payloads
    untouched — and the migration is itself recorded as the next ledger entry. The
    record then SAYS "everything before this point was re-sealed once" instead of
    pretending it had always been chained.
    """
    if not raw_rows:
        return [], 0
    if all(r is not None and "hash" in r and "seq" in r and "prev" in r
           for (r, _line) in raw_rows):
        return [r for (r, _line) in raw_rows], 0
    out, prev = [], LEDGER_GENESIS
    for i, (row, _line) in enumerate(raw_rows, 1):
        row = dict(row or {"kind": "event", "origin": "harness",
                           "_unreadable_line": True})
        row.pop("hash", None)
        row["seq"] = i
        row["prev"] = prev
        row["hash"] = _ledger_hash(row)
        prev = row["hash"]
        out.append(row)
    return out, len(out)


# ── capability ledger: did anything OUTSIDE the loop measure a promotion? ────
# Design audit 2026-11-24: the decisive gap is measured transfer, not mechanism.
# A promotion row is not a capability gain until something outside the loop
# measured it. Append-only JSONL: the status is derived, never stored, and an
# unmeasured promotion stays visible until a measurement covers it.

def _capability_path():
    return os.path.join(os.path.dirname(PROPOSAL_DIR), "improvement", "capability.jsonl")


def _capability_rows(limit=400):
    rows = []
    try:
        with open(_capability_path(), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    try:
        cap = max(1, int(limit or 400))
    except (TypeError, ValueError):
        cap = 400
    return rows[-cap:]


def record_capability(kind, name, proposal="", sha256="", path=""):
    """Append ONE promotion to the capability ledger. Never raises."""
    row = {"kind": "promotion", "ts": round(time.time(), 3),
           "artifact_kind": str(kind or ""), "name": str(name or "").strip(),
           "proposal": str(proposal or ""), "sha256": str(sha256 or ""),
           "path": str(path or ""), "measured": False}
    if not row["name"]:
        return {"ok": False, "error": "capability: name is required"}
    try:
        p = _capability_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        return {"ok": False, "error": "capability ledger write failed: %s" % e}
    return {"ok": True, "recorded": row}


def measure(name, benchmark, metric, value, reference="", date=""):
    """Attach ONE external measurement to a promoted change (operator/benchmark act)."""
    name = str(name or "").strip()
    benchmark = str(benchmark or "").strip()
    metric = str(metric or "").strip()
    if not (name and benchmark and metric):
        return {"ok": False, "error": "measure needs name, benchmark and metric"}
    try:
        num = float(value)
    except (TypeError, ValueError):
        return {"ok": False, "error": "value must be a number (got %r)" % (value,)}
    row = {"kind": "measurement", "ts": round(time.time(), 3), "name": name,
           "benchmark": benchmark, "metric": metric, "value": num,
           "reference": str(reference or ""), "date": str(date or "")}
    try:
        p = _capability_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        return {"ok": False, "error": "capability ledger write failed: %s" % e}
    return {"ok": True, "measurement": row}


def capability_status(limit=400):
    """{promotions, measured, unmeasured_count, unmeasured, last_measurement}.

    A promotion counts as measured only when a measurement for the SAME name is
    NEWER than the promotion (an older measurement describes the parent). An
    empty store answers zeros; nothing is inferred from a run stored elsewhere.
    """
    rows = _capability_rows(limit)
    promos, meas = {}, {}
    for row in rows:
        when = float(row.get("ts") or 0)
        name = str(row.get("name") or "")
        if not name:
            continue
        if row.get("kind") == "promotion":
            promos[name] = {"name": name, "ts": when,
                            "artifact_kind": row.get("artifact_kind"),
                            "proposal": row.get("proposal"), "path": row.get("path")}
        elif row.get("kind") == "measurement":
            if not meas.get(name) or when >= float(meas[name].get("ts") or 0):
                meas[name] = row
    unmeasured = sorted(n for n, p in promos.items()
                        if not meas.get(n)
                        or float(meas[n].get("ts") or 0) < float(p.get("ts") or 0))
    last = max(meas.values(), key=lambda r: float(r.get("ts") or 0)) if meas else None
    return {"ok": True, "promotions": len(promos),
            "measured": len(promos) - len(unmeasured),
            "unmeasured_count": len(unmeasured), "unmeasured": unmeasured[:50],
            "last_measurement": last, "path": _capability_path()}


def _capability_note(rec, sha256="", path=""):
    """Record the decision's artifact on the capability ledger; never breaks it."""
    try:
        record_capability(str((rec or {}).get("scope") or ""),
                          str((rec or {}).get("name") or (rec or {}).get("id") or ""),
                          proposal=str((rec or {}).get("id") or ""),
                          sha256=sha256, path=path)
    except Exception:  # noqa: BLE001 — bookkeeping must never break a decision
        pass


def ledger_add(kind, **fields):
    """Append one improvement event to the audit ledger. Returns the entry.

    `origin` defaults to 'harness' (the loop itself); pass 'reflect'/'mining'/
    'agent'/'user' to say WHERE the artifact came from. Every row carries the
    harness that produced it unless the caller supplies its own `harness=`.
    """
    origin = str(fields.pop("origin", "harness") or "harness")
    entry = {"id": uuid.uuid4().hex[:10], "ts": round(time.time(), 3),
             "kind": str(kind or "event"), "origin": origin}
    entry.update(fields)
    # E-2: an empty stamp (tracing unavailable) writes NO key, so a row never
    # claims an attribution it does not have.
    _stamp = harness_stamp()
    if _stamp:
        entry.setdefault("harness", _stamp)
    try:
        with _ledger_lock():
            rows, migrated = _chain(_ledger_rows())
            head = _ledger_head()
            queued = []
            if migrated:
                # the re-seal is written with the rows it changed, in one file
                _write_atomic(LEDGER_PATH, _ledger_text(rows))
                queued.append({"kind": "ledger.chain_init", "origin": "harness",
                               "id": uuid.uuid4().hex[:10],
                               "ts": round(time.time(), 3), "sealed": migrated,
                               "note": "one-time re-seal: rows written before the "
                                       "hash chain carried no link to their "
                                       "predecessor"})
            queued.append(entry)
            for row in queued:
                row["seq"] = (rows[-1]["seq"] + 1) if rows else head["seq"] + 1
                row["prev"] = rows[-1]["hash"] if rows else head["hash"]
                row["hash"] = _ledger_hash(row)
                rows.append(row)
            # 1. the entry itself must survive a crash, so it lands FIRST.
            with open(LEDGER_PATH, "a", encoding="utf-8") as f:
                for row in queued:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
            # 2. the anchor moves to the row just written (and, at the cap, to the
            #    eviction point), then 3. the window shrinks. A crash between 2 and
            #    3 is `interrupted-trim` and `repair_ledger` completes it; a crash
            #    between 1 and 2 leaves an entry one seq AHEAD of the anchor, which
            #    verify reports as `ahead`, not as tampering.
            anchor = {"seq": head["seq"], "hash": head["hash"],
                      "evicted": int(head.get("evicted") or 0),
                      "last_seq": rows[-1]["seq"], "last_hash": rows[-1]["hash"]}
            keep = len(rows)
            if len(rows) > LEDGER_MAX:
                cut = rows[:-LEDGER_MAX]
                last = cut[-1]
                keep = LEDGER_MAX
                anchor.update({"seq": last["seq"], "hash": last["hash"],
                               "evicted": int(head.get("evicted") or 0) + len(cut)})
            _write_atomic(LEDGER_HEAD_PATH, json.dumps(anchor, sort_keys=True) + "\n")
            if keep != len(rows):
                _write_atomic(LEDGER_PATH, _ledger_text(rows[-keep:]))
    except OSError:
        pass
    if origin != "matrix":
        try:
            from longrun.core import matrix as _mtx
            _mtx.call_hook("util", "on_ledger_add", entry, default=None)
        except Exception:  # noqa: BLE001
            pass
    return entry


def _ledger_fail(code, index, row, detail, head=None, checked=0):
    return {"ok": False, "code": code, "checked": checked,
            "first_bad": {"index": index, "seq": (row or {}).get("seq"),
                          "id": (row or {}).get("id"),
                          "kind": (row or {}).get("kind"), "detail": detail},
            "head": head or _ledger_head()}


def verify_ledger():
    """Is the ledger SELF-CONSISTENT? Names the first broken link; never guesses.

    Checks, in file order: the digest of every row, each row's `prev` against its
    predecessor, `seq` continuity, and the first row against the recorded head.
    `ok` means "these rows were not altered, reordered, deleted from the middle or
    truncated without a recorded eviction" — NOT "every action was logged"
    (2609.30266). `interrupted-trim` is a crash state, not tampering, and
    `repair_ledger` completes it.
    """
    raw = _ledger_rows()
    head = _ledger_head()
    if not raw:
        # An anchor that recorded rows proves the window was not empty: a trim
        # always leaves LEDGER_MAX rows, so "no rows at all" is a deletion.
        if head.get("last_seq", 0) > 0:
            return _ledger_fail("truncated", 0, None,
                                "the ledger is empty but the anchor recorded rows "
                                "up to seq %s (file removed or emptied?)"
                                % head.get("last_seq"), head, 0)
        return {"ok": True, "code": "empty", "checked": 0, "rows": 0,
                "head": head, "evicted": head.get("evicted", 0)}
    for i, (row, _line) in enumerate(raw):
        if row is None:
            return _ledger_fail("corrupt-line", i, None,
                                "line %d is not a JSON object" % (i + 1), head, i)
        checked = i + 1
        if not all(k in row for k in ("seq", "prev", "hash")):
            return _ledger_fail("unchained", i, row,
                                "row has no seq/prev/hash (written outside "
                                "ledger_add)", head, checked)
        if _ledger_hash(row) != row.get("hash"):
            return _ledger_fail("hash-mismatch", i, row,
                                "row %s was altered after it was written"
                                % row.get("id"), head, checked)
        if i == 0:
            if row.get("seq") == head.get("seq") and row.get("hash") == head.get("hash"):
                return _ledger_fail("interrupted-trim", 0, row,
                                    "the head names this row, which is still in "
                                    "the window: a trim was recorded but not "
                                    "completed (repairable)", head, checked)
            if row.get("prev") != head.get("hash") or row.get("seq") != head.get("seq", 0) + 1:
                return _ledger_fail("head-mismatch", 0, row,
                                    "the first row does not link back to the "
                                    "recorded head (rows removed without an "
                                    "eviction record?)", head, checked)
        else:
            prev = raw[i - 1][0] or {}
            if row.get("prev") != prev.get("hash"):
                return _ledger_fail("broken-link", i, row,
                                    "row %s does not link to the row before it"
                                    % row.get("id"), head, checked)
            if row.get("seq") != (prev.get("seq") or 0) + 1:
                return _ledger_fail("gap", i, row,
                                    "seq jumps from %s to %s"
                                    % (prev.get("seq"), row.get("seq")), head, checked)
    last = raw[-1][0] or {}
    ahead = 0
    if (last.get("seq") or 0) != head.get("last_seq", 0):
        if (last.get("seq") or 0) > head.get("last_seq", 0):
            # append landed, the anchor update did not: a crash, not tampering
            ahead = last["seq"] - head["last_seq"]
        else:
            return _ledger_fail("truncated", len(raw) - 1, last,
                                "the window ends at seq %s but the anchor recorded "
                                "seq %s (rows removed from the end?)"
                                % (last.get("seq"), head.get("last_seq")),
                                head, len(raw))
    over = len(raw) - LEDGER_MAX
    return {"ok": True, "code": "ok", "checked": len(raw), "rows": len(raw),
            "head": head, "evicted": head.get("evicted", 0), "ahead": ahead,
            "over_cap": over if over > 0 else 0,
            "last": {"seq": last.get("seq"), "id": last.get("id"),
                     "ts": last.get("ts"), "hash": last.get("hash")}}


def repair_ledger():
    """Complete an interrupted trim. Refuses every other inconsistency.

    Only `interrupted-trim` is repairable here: the head says a row was evicted and
    the row is still in the window, so the window is dropped to the rows the head
    no longer points at. A `hash-mismatch`/`gap`/`head-mismatch` is evidence, and
    evidence is never rewritten to make a check green.
    """
    rep = verify_ledger()
    if rep.get("ok"):
        return {"ok": True, "code": rep.get("code"), "repaired": False,
                "stat": rep}
    if rep.get("code") != "interrupted-trim":
        return {"ok": False, "code": rep.get("code"), "repaired": False,
                "error": "refusing to rewrite %s: that is evidence, not a crash"
                         % rep.get("code"), "stat": rep}
    try:
        with _ledger_lock():
            raw = _ledger_rows()
            head = _ledger_head()
            keep = [r for (r, _l) in raw
                    if r is not None and (r.get("seq") or 0) > head.get("seq", 0)]
            _write_atomic(LEDGER_PATH, _ledger_text(keep))
    except OSError as exc:
        return {"ok": False, "code": rep.get("code"), "repaired": False,
                "error": str(exc)}
    after = verify_ledger()
    return {"ok": bool(after.get("ok")), "code": after.get("code"),
            "repaired": True, "dropped": len(raw) - len(keep), "stat": after}


def ledger_tail(limit=60):
    """The most recent ledger entries, NEWEST FIRST (for the WebUI changelog)."""
    raw = _ledger_rows()
    out = [row for (row, _line) in raw if row is not None]
    if not out:
        return []
    return out[-int(limit):][::-1]


def approval_kind(name):
    """JAG-451: the configured approval policy for a category.

    Reads `approvals.kinds.<name>` from the tool registry config (Settings ▸
    Tools & approvals). Returns 'auto' | 'required' | 'denied', or '' when unset
    (callers then keep their own default). Never raises.
    """
    try:
        from longrun.tools import registry
        kinds = (registry.load_config().get("approvals") or {}).get("kinds") or {}
        v = str(kinds.get(name) or "").strip().lower()
        return v if v in ("auto", "required", "denied") else ""
    except Exception:  # noqa: BLE001 — a policy lookup must never break a turn
        return ""


# ------------------------------------------------------- provenance stamp ----
# JAG-447: every improvement artifact the harness produces — on its own or because
# the agent asked — is appended to the ledger above, with its provenance
# (`origin`) and the file it touched, so the WebUI can show a truthful changelog
# and the operator can always tell auto-generated from hand-written.

def _digest_map(mapping):
    """One short hash over a {filename: digest} map, order-independent."""
    text = "\n".join("%s=%s" % (k, mapping[k]) for k in sorted(mapping or {}))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def harness_stamp(config_dir=None):
    """Which harness produced a record: revision + config/overlay digests (E-2).

    E-2 (2026-11-04): a lesson, a proposal and a review carried only
    `id/ts/kind/origin`, so stale advice could not be told apart from current
    advice and a decision could not be tied to the code that made it. The digests
    already exist for traced runs — `tracing.build_manifest` is the ONE
    implementation, not a second one — this makes them small enough to stamp on
    every row. Never raises: attribution must not lose the audit record.
    """
    try:
        m = tracing.build_manifest("improvement", config_dir=config_dir)
        return {"revision": m.get("revision"),
                "config": _digest_map(m.get("config")),
                "overlay": m.get("overlay")}
    except Exception:  # noqa: BLE001 — a broken stamp must never drop the writer
        return {}


# ------------------------------------------------------- LLM review (JAG-491) --
# The backlog grows on its own (proposals, distilled lessons, mined skills). Some
# of it becomes stale: a later change implemented the same idea, or a mechanism
# replaced it. This pass asks a REAL model to audit every artifact against the
# CURRENT code (retrieved from the codebase index) and classify it. It is one
# feature used by two callers — the Improvement panel button and the `improve`
# tool — never a second implementation.
REVIEW_DIR = os.path.join(IMPROVEMENT_DIR, "reviews")
REVIEW_VERDICTS = ("keep", "implemented", "obsolete", "update", "conflict")
REVIEW_SYSTEM = (
    "You audit a coding agent's self-improvement backlog against the CURRENT "
    "codebase. For EACH artifact decide exactly one verdict:\n"
    "  keep        = still valid, not implemented, worth keeping as is\n"
    "  implemented = the current code already does this (evidence shows it)\n"
    "  obsolete    = superseded by a newer mechanism, or no longer relevant\n"
    "  update      = direction is valid but the wording/scope must change; "
    "write the replacement in `rewritten`\n"
    "  conflict    = contradicts another artifact or the current code\n"
    "Be conservative: without evidence of implementation, do not say "
    "`implemented`. Reply with ONLY a JSON object, no prose, no code fences:\n"
    '{"verdicts":[{"id":"<artifact id>","verdict":"keep|implemented|obsolete|'
    'update|conflict","confidence":0.0,"why":"one sentence",'
    '"rewritten":"new text when verdict=update, else empty"}]}'
)


def memory_artifacts(limit=200):
    """The memory records that ARE self-improvement artifacts (ONE policy).

    d76702ab754e: the LLM backlog review and the Improvement panel used to walk
    `memory.query` on their own, with the same three rules copied into both — skip
    user-written memory (the agent writes memory FREELY, so its own notes are not
    harness improvements), skip empty text, and label a record with no origin
    `unattributed`. Two copies of that rule can drift, and then the review audits a
    backlog the panel does not show (or the reverse). Each caller adds the fields it
    needs; WHICH records are in scope is decided only here.
    """
    rows = []
    try:
        from longrun.memory import memory as memory_mod
        for r in memory_mod.query(None, None, limit=max(1, int(limit or 200))):
            origin = str(r.get("source") or r.get("origin") or "").strip()
            if origin == "user":
                continue
            text = str(r.get("content") or "").strip()
            if not text:
                continue
            kind = r.get("kind") or ""
            rows.append({
                "mid": r.get("mid") or "", "ts": r.get("ts"), "kind": kind,
                "origin": origin or "unattributed",
                "session": str(r.get("session") or ""), "text": text,
                "path": "data/memory/" + memory_mod.MEMORY_FIELDS.get(kind, "other.md"),
            })
    except Exception:  # noqa: BLE001 — a memory hiccup must not kill the panel
        pass
    return rows


def _artifact_items(limit=40):
    """Every self-improvement artifact, deduped: proposals then distilled memory.

    Memory written by the USER is out of scope (it is not a harness
    improvement); memory with no origin is kept, labelled `unattributed`.
    """
    items, seen = [], set()
    for p in list_proposals():
        text = str(p.get("content") or "").strip()
        if not text:
            continue
        key = (p.get("scope"), text)
        if key in seen:
            continue
        seen.add(key)
        items.append({"id": p.get("id"), "kind": "proposal",
                      "scope": p.get("scope"), "status": p.get("status"),
                      "origin": p.get("origin") or "agent", "text": text,
                      "reason": str(p.get("reason") or "")[:400],
                      "target": p.get("target_path") or ""})
    for r in memory_artifacts(200):
        key = ("memory", r["text"])
        if key in seen:
            continue
        seen.add(key)
        items.append({"id": r["mid"], "kind": "memory",
                      "scope": r["kind"], "status": "stored",
                      "origin": r["origin"], "text": r["text"],
                      "reason": "", "target": "data/memory"})
    return items[:max(1, int(limit or 40))]


def _evidence(text, k=3):
    """Codebase snippets that mention this artifact (best effort, no build)."""
    try:
        from longrun.memory import codeindex
        words = list(dict.fromkeys(re.findall(r"[A-Za-z0-9_]{4,}", text)))[:12]
        if not words:
            return []
        res = codeindex.search(REPO, " ".join(words), k=k)
        return [{"path": r.get("path"), "line": r.get("start"),
                 "snippet": (r.get("snippet") or "")[:280]}
                for r in (res.get("results") or [])]
    except Exception:  # noqa: BLE001 — no index must not block a review
        return []


def _parse_verdicts(answer):
    """Extract the verdict list from the verifier's reply (JSON array or `{verdicts:[...]}`)."""
    from longrun.util.textkit import iter_json_objects as _scan
    for data in _scan(str(answer or "")):
        if isinstance(data, dict):
            data = data.get("verdicts") or data.get("items") or []
        if isinstance(data, list):
            return [v for v in data if isinstance(v, dict)]
    return []


def single_shot(messages, model=None, role="reviewer", timeout=180, max_tokens=4000):
    """ONE non-agentic completion -> (answer, model_used). The only owner.

    Both model-driven judgements in this module call it (the backlog reviewer and,
    since EV-22, the self-evolve abstraction), so role/model policy, the no-op
    delta sink and the timeout live in one place instead of being copy-pasted.

    E-1 (2026-11-04): `roles.<role>.model` is read HERE and passed as the primary.
    Without it the configured `reviewer` pin was only a failover candidate —
    `stream_with_fallback` takes its primary from `routing.pick()`, which reads
    `pattern` and never `model` — so the review silently ran on the model that
    produced the artifact. A review by the producer is not a second opinion.
    """
    from longrun.core import server
    from longrun.model import routing
    model = model or routing.role_model(role)
    answer, _think, used = server.stream_with_fallback(
        messages, model, role, lambda *_a: None, timeout=timeout,
        max_tokens=max_tokens)
    return answer, used


def _review_batch(batch, model):
    """One LLM call for a small batch -> (verdicts, model_used)."""
    payload = [{"id": it["id"], "kind": it["kind"], "scope": it["scope"],
                "origin": it["origin"], "text": it["text"][:1500],
                "reason": it["reason"], "evidence": it.get("evidence") or []}
               for it in batch]
    msgs = [{"role": "system", "content": REVIEW_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
    answer, used = single_shot(msgs, model=model, role="reviewer", timeout=180,
                               max_tokens=4000)
    return _parse_verdicts(answer), used


def latest_review():
    """The newest persisted review report (or None)."""
    try:
        names = sorted(f for f in os.listdir(REVIEW_DIR) if f.endswith(".json"))
    except OSError:
        return None
    if not names:
        return None
    try:
        with open(os.path.join(REVIEW_DIR, names[-1]), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_review(report):
    os.makedirs(REVIEW_DIR, exist_ok=True)
    path = os.path.join(REVIEW_DIR,
                        time.strftime("%Y%m%d-%H%M%S", time.localtime(report["ts"])) + ".json")
    write_json(path, report)
    try:
        names = sorted(f for f in os.listdir(REVIEW_DIR) if f.endswith(".json"))
        for old in names[:-20]:
            os.unlink(os.path.join(REVIEW_DIR, old))
    except OSError:
        pass
    return path


def review(limit=24, model=None, batch=6):
    """Audit the improvement backlog with an LLM against the current code.

    Returns ``{ok, ts, model, counts, items:[...], report}``. Each item keeps its
    original fields plus ``verdict``/``why``/``rewritten``/``evidence``. Nothing
    is applied automatically: `implemented`/`obsolete` are findings, `update`
    carries the proposed replacement, and the human (or the agent) decides.
    """
    items = _artifact_items(limit)
    report = {"ok": True, "ts": time.time(), "model": "", "items": [],
              "harness": harness_stamp(),
              "counts": {v: 0 for v in REVIEW_VERDICTS}, "unrated": 0}
    if not items:
        report["note"] = "no improvement artifacts to review"
        report["ts"] = time.time()
        report["report"] = _save_review(report)
        return report
    for it in items:
        it["evidence"] = _evidence(it["text"])
    used_models = set()
    try:
        for i in range(0, len(items), max(1, int(batch or 6))):
            chunk = items[i:i + max(1, int(batch or 6))]
            verdicts, used = _review_batch(chunk, model)
            if used:
                used_models.add(str(used))
            by_id = {str(v.get("id")): v for v in verdicts}
            for it in chunk:
                v = by_id.get(str(it["id"])) or {}
                verdict = str(v.get("verdict") or "").strip().lower()
                if verdict not in REVIEW_VERDICTS:
                    verdict = "unknown"
                row = dict(it)
                row["verdict"] = verdict
                try:
                    row["confidence"] = round(float(v.get("confidence") or 0), 2)
                except (TypeError, ValueError):
                    row["confidence"] = 0.0
                row["why"] = str(v.get("why") or "")[:800]
                row["rewritten"] = str(v.get("rewritten") or "")[:4000] \
                    if verdict == "update" else ""
                if verdict == "unknown":
                    report["unrated"] += 1
                else:
                    report["counts"][verdict] += 1
                report["items"].append(row)
    except Exception as e:  # noqa: BLE001 — report what was reviewed so far
        report["ok"] = False
        report["error"] = "%s: %s" % (type(e).__name__, e)
    report["model"] = ", ".join(sorted(used_models))
    report["report"] = _save_review(report)
    if report["items"]:
        try:
            ledger_add("review", origin="reflect", model=report["model"],
                       reviewed=len(report["items"]), counts=report["counts"],
                       path=os.path.relpath(report["report"], REPO))
        except Exception:  # noqa: BLE001 — the audit must not fail the review
            pass
    return report


#: Minimum reviewer confidence before a verdict may touch memory. Below
#: it the item is reported as skipped, never applied.
REVIEW_APPLY_MIN_CONFIDENCE = 0.7

_APPLY_PATH = os.path.join(IMPROVEMENT_DIR, "review_applied.json")


def _load_applied():
    try:
        with open(_APPLY_PATH, encoding="utf-8") as f:
            return set(json.load(f) or [])
    except (OSError, ValueError):
        return set()


def _save_applied(keys):
    try:
        from longrun.util.fswrite import write_json as _wj
        _wj(_APPLY_PATH, sorted(keys))
    except Exception:  # noqa: BLE001 — idempotence memory must never break apply
        pass


def _apply_key(it):
    raw = "%s|%s|%s|%s" % (it.get("id"), it.get("verdict"),
                           it.get("rewritten") or "",
                           hashlib.sha256(str(it.get("text") or "")
                                          .encode("utf-8")).hexdigest()[:12])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def review_apply(report=None, min_confidence=REVIEW_APPLY_MIN_CONFIDENCE,
                 limit=60):
    """Apply a persisted review's verdicts to MEMORY artifacts only.

    ``implemented``/``obsolete`` -> ``memory.invalidate`` tombstone;
    ``update`` -> store the rewritten text, then ``memory.supersede`` the old
    record to the new one. Proposals are skipped (they live in ``decide()``),
    user-origin memory is never in the audit scope (see ``memory_artifacts``),
    and low-confidence items are reported, not applied. Idempotent: a key file
    (``review_applied.json``) remembers what was applied, so re-running the
    same report is a no-op. Returns counts + per-item outcomes; never raises.
    """
    from longrun.memory import memory as memory_mod
    rep = report if isinstance(report, dict) else (latest_review() or {})
    items = rep.get("items") or []
    applied = _load_applied()
    out = {"ok": True, "ts": time.time(), "report": rep.get("report") or "",
           "applied": [], "skipped": [], "errors": [],
           "counts": {"invalidated": 0, "superseded": 0, "skipped": 0}}
    try:
        min_conf = float(min_confidence)
    except (TypeError, ValueError):
        min_conf = REVIEW_APPLY_MIN_CONFIDENCE
    n = 0
    for it in items:
        if n >= max(1, int(limit or 60)):
            out["skipped"].append({"id": it.get("id"), "reason": "limit reached"})
            continue
        verdict = str(it.get("verdict") or "").strip().lower()
        mid = str(it.get("id") or "").strip()
        kind = str(it.get("kind") or "").strip()
        if kind != "memory" or not mid:
            out["skipped"].append({"id": it.get("id"),
                                   "reason": "not a memory artifact"})
            continue
        if verdict not in ("implemented", "obsolete", "update"):
            out["skipped"].append({"id": mid, "reason": "verdict=%s" % (verdict or "?")})
            continue
        try:
            conf = float(it.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < min_conf:
            out["skipped"].append({"id": mid, "reason": "confidence %.2f < %.2f"
                                   % (conf, min_conf)})
            continue
        key = _apply_key(it)
        if key in applied:
            out["skipped"].append({"id": mid, "reason": "already applied"})
            continue
        why = str(it.get("why") or "")[:400]
        try:
            if verdict == "update":
                rewritten = str(it.get("rewritten") or "").strip()[:4000]
                if not rewritten:
                    out["skipped"].append({"id": mid,
                                           "reason": "update without rewritten"})
                    continue
                scope = str(it.get("scope") or "agent.note").strip()
                if scope not in memory_mod.MEMORY_FIELDS:
                    scope = "agent.note"
                rec = memory_mod.store(
                    scope, rewritten, origin="reflect", source="review_apply",
                    trigger="review_apply")
                memory_mod.supersede(mid, by=rec.get("mid"),
                                     reason=("review update: " + why)[:500])
                out["applied"].append({"id": mid, "verdict": verdict,
                                       "new_id": rec.get("mid")})
                out["counts"]["superseded"] += 1
            else:
                memory_mod.invalidate(
                    mid, reason=("review %s: %s" % (verdict, why))[:500])
                out["applied"].append({"id": mid, "verdict": verdict})
                out["counts"]["invalidated"] += 1
            applied.add(key)
            n += 1
        except Exception as e:  # noqa: BLE001 — one bad item never stops the batch
            out["errors"].append({"id": mid, "error": "%s: %s"
                                  % (type(e).__name__, e)})
    out["counts"]["skipped"] = len(out["skipped"])
    if out["applied"]:
        _save_applied(applied)
        try:
            ledger_add("review_apply", origin="reflect",
                       invalidated=out["counts"]["invalidated"],
                       superseded=out["counts"]["superseded"],
                       skipped=out["counts"]["skipped"],
                       report=out["report"])
        except Exception:  # noqa: BLE001 — audit must not fail the apply
            pass
    return out


def _path(pid):
    # JAG-231: `pid` comes from the client (approve/deny). A non-string crashed
    # (`pid + ".json"` -> TypeError, dropping the connection) and a
    # traversal-shaped id could escape the proposals store. Only a plain token
    # ever matches a real proposal id ("<epoch-ms>-<scope>").
    if not isinstance(pid, str) or not re.match(r"^[A-Za-z0-9_-]{1,80}$", pid):
        raise ValueError("invalid proposal id")
    return os.path.join(PROPOSAL_DIR, pid + ".json")


def sweep_drafts():
    """Delete junk drafts (the ONLY owner of when the sweep runs, and where).

    2a1814818420: the sweep used to live only in the `improve` tool's mine branch, so
    drafts written by the end-of-turn pass were never pruned — the store held 77
    legacy 2-tool drafts (`min_len` is 3 since 94d1bdc3d0b0) that the panel then showed
    as new material. `mine_once` sweeps, so both callers get the same store.
    Never raises.
    """
    try:
        from longrun.util import skills_miner
        return (skills_miner.prune_junk(DRAFT_DIR, skills_miner.cfg()) or {}).get("removed") or []
    except Exception:  # noqa: BLE001 — a sweep must never break mining
        return []


def list_drafts(limit=50):
    """Machine-mined skill drafts awaiting verify/promote (read-only view).

    A draft is material, not a proposal: it becomes one only when someone states
    what it accomplishes. Without this view self-evolve produced folders the
    operator could not see anywhere (the panel counts proposals and INSTALLED
    skills, and a draft is neither). Unreadable folders are counted, never
    dropped silently.
    """
    rows, unreadable = [], 0
    try:
        names = sorted(os.listdir(DRAFT_DIR))
    except OSError:
        return {"drafts": [], "total": 0, "unreadable": 0}
    for name in names:
        folder = os.path.join(DRAFT_DIR, name)
        if not os.path.isdir(folder):
            continue
        try:
            with open(os.path.join(folder, "proposal.json"), encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            unreadable += 1
            continue
        if not isinstance(rec, dict):
            unreadable += 1
            continue
        verify = rec.get("verify") if isinstance(rec.get("verify"), dict) else {}
        # EV-16: a draft that was forged IS a live Matrix tool, so the panel must
        # say so instead of offering a forge that can only be refused as a clobber.
        # The file is checked, not the recorded field: a removed tool is not live.
        pattern = [str(x) for x in (rec.get("pattern") or [])]
        rec_mt = rec.get("matrix_tool") if isinstance(rec.get("matrix_tool"), dict) else {}
        ab = rec.get("abstract") if isinstance(rec.get("abstract"), dict) else {}
        forged = ""
        if pattern:
            try:
                from longrun.util import skills_miner as _se
                # The namespace the forge RECORDED wins (a forge may be given an
                # explicit name); the semantic name from EV-22 and the derived
                # default follow. Either way the MODULE decides.
                cands = [str(rec_mt.get("namespace") or ""),
                         str(ab.get("namespace") or "") if ab.get("compact") else "",
                         _se.forge_target(pattern)[1]]
                for ns in cands:
                    if not ns:
                        continue
                    tpath, _tns = _se.forge_target(pattern, ns)
                    if os.path.isfile(tpath):
                        forged = ns
                        break
            except Exception:  # noqa: BLE001 — a read-only view must never fail on this
                forged = ""
        rows.append({"name": str(rec.get("name") or name),
                     "status": str(rec.get("status") or "proposed"),
                     "support": int(rec.get("support") or 0),
                     "steps": int(rec.get("length") or len(pattern)),
                     # EV-11: the sequence IS the material. Without it the panel
                     # showed a step COUNT, so neither the operator nor a live
                     # check could tell what the draft replays.
                     "pattern": pattern,
                     "matrix_tool": forged,
                     # EV-22: what the sequence MEANS (the abstraction step), so
                     # the panel can show a goal instead of a slug.
                     "abstract": {"compact": bool(ab.get("compact")),
                                  "name": str(ab.get("name") or ""),
                                  "goal": str(ab.get("goal") or ""),
                                  "why": str(ab.get("why") or ""),
                                  "confidence": float(ab.get("confidence") or 0.0)}
                                 if ab else {},
                     "created": float(rec.get("created") or 0),
                     "green_streak": int(rec.get("green_streak") or 0),
                     "verified": bool(verify.get("green")) if verify else None,
                     "path": folder})
    rows.sort(key=lambda r: r.get("created") or 0, reverse=True)
    total = len(rows)
    try:
        cap = max(1, int(limit))
    except (TypeError, ValueError):
        cap = 50
    return {"drafts": rows[:cap], "total": total, "unreadable": unreadable}


def discard_draft(path):
    """Move ONE mined draft OUT of the store — never delete it.

    2026-12-10: the store held 192 drafts against 2 archived skills: mining adds
    material on every high-signal turn and the panel offered only verify/promote/
    name/forge, so a draft nobody wants could never leave. `_discarded` lives
    under the proposals root, NOT under `DRAFT_DIR`, so `list_drafts` stops
    counting it while the bytes stay recoverable. An ARCHIVED draft is refused:
    it is an installed skill, and the skill is retired from the skills tree, not
    from the draft store.
    """
    src = os.path.realpath(str(path or "").strip())
    root = os.path.realpath(DRAFT_DIR)
    if not src or os.path.dirname(src) != root:
        return {"ok": False, "error": "discard path must be a draft folder under %s" % root}
    if not os.path.isdir(src):
        return {"ok": False, "error": "no such draft folder: %s" % src}
    try:
        with open(os.path.join(src, "proposal.json"), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return {"ok": False, "error": "not a draft folder (no readable proposal.json)"}
    if not isinstance(rec, dict):
        return {"ok": False, "error": "not a draft folder (proposal.json is not an object)"}
    if str(rec.get("status") or "") == "archived":
        return {"ok": False, "error": "this draft is archived (installed); retire the skill "
                                      "in the skills tree instead"}
    out = os.path.join(PROPOSAL_DIR, "_discarded")
    name = os.path.basename(src)
    try:
        os.makedirs(out, exist_ok=True)
        dest = os.path.join(out, name)
        if os.path.exists(dest):
            dest = os.path.join(out, "%s-%d" % (name, int(time.time())))
        os.replace(src, dest)
    except OSError as e:  # noqa: BLE001 — a refused move is data, not a crash
        return {"ok": False, "error": "cannot move the draft: %s" % e}
    try:
        ledger_add("discard", origin="user", name=str(rec.get("name") or name),
                   path=os.path.relpath(dest, REPO))
    except Exception:  # noqa: BLE001 — the move happened; a ledger hiccup must not undo it
        pass
    return {"ok": True, "name": str(rec.get("name") or name), "moved_to": dest}


def list_forged():
    """Forged Matrix tools, with whether each was used AFTER it landed (EV-20).

    arXiv 2610.34938: the open question of harness self-evolution is not "can it
    write a change" but "did the change help on later tasks"; 4 of 12 implemented
    changes in that study reduced nothing. This is the same fact for our forged
    tools, read from the recorded runs — no score, no guess.
    """
    try:
        from longrun.util import skills_miner
        return skills_miner.forged_usage()
    except Exception as e:  # noqa: BLE001 — a read-only view must never break the panel
        return {"ok": False, "error": "forged usage unavailable: %s" % e,
                "tools": [], "count": 0, "unused": 0}


def clip(text, limit=500):
    """Truncate `text` at a WORD boundary, with an explicit marker ('' = as-is).

    2026-12-08 (operator's screenshot): `reason=why[:500]` cut the live proposal's
    reason mid-word — the card showed `... Thre` — and printed that broken tail as
    if it were the sentence. A hard slice is not a summary, it is a corrupted
    string: the reader cannot tell a cut from the model's own typo.

    The cut falls on the last whitespace before `limit` (only when that boundary is
    past the halfway mark, so a long unbroken token is still bounded) and the result
    SAYS it was cut, so a reader knows more exists — the full text stays behind the
    card's `▶ full text` disclosure. The returned string never exceeds `limit`.
    """
    s = str(text if text is not None else "")
    if len(s) <= limit:
        return s
    marker = " […"
    head = s[:max(0, limit - len(marker) - 1)]
    cut = head.rfind(" ")
    if cut > limit // 2:
        head = head[:cut]
    return head.rstrip() + marker + "]"


def propose(scope, content, reason="", target_path="", ws=None, origin="agent",
            experiment=None, artifacts=None, delta=None):
    """Register a PROPOSAL (writes nothing definitive).

    `ws` is the workspace the rule will be written to in case of approve:
    it is captured NOW (the workspace may change before the decision),
    so `decide` writes to the right project and not the "current" one.

    `origin` (JAG-447) is the provenance key: 'agent' when the model asked for
    it via the `improve` tool, 'mining' for a selfevolve draft, 'user' for a
    hand-authored one. It is shown in the WebUI and stamped on the ledger.
    `experiment` carries matched-run evidence for a harness proposal; approval
    refuses a harness proposal without it. `artifacts` is the EXACT learned
    bundle (kind, name, content, sha256) that approving a Matrix proposal writes
    — the approval is bound to those hashes, never to a re-read of the model.
    `delta` (S1) is the machine-applicable registry-row change a `registry`
    proposal carries — `decide(approve)` applies exactly those bytes.
    """
    if ws is None:
        try:
            from longrun.memory import rules
            ws = rules.get_workspace()
        except Exception:  # noqa: BLE001 — the ws must never break the proposal
            ws = ""
    os.makedirs(PROPOSAL_DIR, exist_ok=True)
    pid = "%d-%s" % (int(time.time() * 1000), scope)
    rec = {"id": pid, "ts": time.time(), "scope": scope,
           "content": str(content)[:8000], "reason": clip(reason, 500),
           "target_path": target_path, "status": "pending", "ws": ws,
           "origin": str(origin or "agent")}
    if scope in PREDICTION_GATE_SCOPES and rec["origin"] in PREDICTION_GATE_ORIGINS:
        rec["prediction_gate"] = True
    if experiment is not None:
        rec["experiment"] = experiment
    if artifacts:
        rec["artifacts"] = artifacts
    if delta is not None:
        rec["delta"] = delta
    write_json(_path(pid), rec)
    try:
        ledger_add("proposal", origin=rec["origin"], scope=scope, proposal=pid,
                   path=os.path.join("data", "proposals", pid + ".json"),
                   summary=str(content)[:160])
    except Exception:  # noqa: BLE001 — the audit must never break a proposal
        pass
    return rec


def get_proposal(pid):
    try:
        with open(_path(pid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def list_proposals(status=None):
    """All proposals, newest first. `status` filters ('pending', 'approved'…).

    Round 74: a PENDING registry proposal whose `delta` the registry refuses can
    never be approved (the inbox blocks it), yet the panel counted it as pending
    work. Measured 2026-11-18: one pending proposal removes `grep[^\\n]*\\.env`, a
    rule deleted in round 65, so `apply_delta` would be a no-op. Such a record
    carries `stale` (the reason) and is excluded from the pending count; the stored
    status stays the historical fact.
    """
    out = []
    try:
        for fn in sorted(os.listdir(PROPOSAL_DIR)):
            if fn.endswith(".json"):
                p = get_proposal(fn[:-5])
                if p and (status is None or p.get("status") == status):
                    out.append(p)
    except OSError:
        pass
    out.sort(key=lambda r: r.get("ts", 0), reverse=True)
    for rec in out:
        why = _stale_reason(rec)
        if why:
            rec["stale"] = why
    return out


def _stale_reason(rec):
    """Why a PENDING proposal can no longer change anything (None = live).

    A registry delta is judged by its owner validator (`registry.delta_error`); a
    prompt delta by its own exact anchor, which must still occur exactly once (and
    the recorded digest must still match) — a proposal whose anchor went stale is
    VISIBLY dead, not a live button (2026-12-30).
    """
    if not isinstance(rec, dict) or rec.get("status") != "pending":
        return None
    delta = rec.get("delta")
    if not isinstance(delta, dict):
        return None
    scope = rec.get("scope")
    if scope == "registry":
        try:
            from longrun.tools import registry
            why = registry.delta_error(delta)
        except Exception as exc:  # noqa: BLE001 — never fail OPEN on one record
            # A validator that cannot run proves NOTHING: reporting the delta
            # "live" would render a dead proposal as an approvable button.
            return "cannot be verified: the registry validator failed (%s)" % exc
        return ("cannot be applied: " + why) if why else None
    if scope == "prompt":
        anchor = str(delta.get("anchor") or "")
        if not anchor:
            return None
        cur = _prompt_text()
        if cur is None:
            # An unreadable prompt file cannot prove the anchor still applies.
            return "cannot be verified: the prompt file is unreadable"
        base = str(delta.get("base_sha256") or "")
        if base and hashlib.sha256(cur.encode("utf-8")).hexdigest() != base:
            # Mirrors `decide`: a recorded digest that moved means the bytes the
            # operator would approve are no longer the bytes on disk.
            return "cannot be applied: the prompt file changed since the proposal"
        n = cur.count(anchor)
        if n != 1:
            return ("cannot be applied: the prompt anchor occurs %d times "
                    "(need exactly 1)" % n)
        return None
    return None


_PROMPT_CACHE = {"key": None, "text": None}


def _prompt_text():
    """PROMPT_PATH's text, cached by (mtime, size) — `_stale_reason` runs per
    proposal in one approval listing, so reading the whole file each time was
    O(proposals x prompt size). None when unreadable (the caller fails closed)."""
    try:
        st = os.stat(PROMPT_PATH)
    except OSError:
        return None
    key = (PROMPT_PATH, st.st_mtime_ns, st.st_size)
    if _PROMPT_CACHE.get("key") == key:
        return _PROMPT_CACHE.get("text")
    try:
        with open(PROMPT_PATH, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return None
    _PROMPT_CACHE["key"], _PROMPT_CACHE["text"] = key, text
    return text


#: public name: the approval view (`tools/approvals.py`) asks THIS owner rather than
#: re-implementing the staleness rule (one truth per fact).
stale_reason = _stale_reason


def age_days(rec, now=None):
    """How long a proposal has been waiting, in days (0.0 when ts is unusable).

    Measured 2026-12-30: eight pending registry proposals sat 13 days and nothing
    on any surface said how old they were, so a live case and a dead one looked
    identical in the queue.
    """
    try:
        ts = float((rec or {}).get("ts") or 0)
    except (TypeError, ValueError):
        return 0.0
    if ts <= 0:
        return 0.0
    now = time.time() if now is None else float(now)
    return round(max(0.0, (now - ts) / 86400.0), 1)


def pending_backlog(now=None, exclude=None, rows=None):
    """The UNDECIDED proposal backlog as ONE cheap read.

    {pending, oldest_age_days, oldest, by_scope} — derived from the SAME listing
    the panel shows (`list_proposals`, or rows a caller already scanned), never a
    second truth. `exclude` drops one proposal id, so a freshly created proposal
    can tell the operator how many OTHERS are still waiting.
    """
    now = time.time() if now is None else float(now)
    if rows is None:
        rows = list_proposals(status="pending")
    by_scope, oldest, oldest_age, n = {}, None, 0.0, 0
    for rec in rows or []:
        if not isinstance(rec, dict) or rec.get("status") != "pending":
            continue
        if exclude and str(rec.get("id") or "") == str(exclude):
            continue
        n += 1
        sc = str(rec.get("scope") or "?")
        by_scope[sc] = by_scope.get(sc, 0) + 1
        age = age_days(rec, now)
        if oldest is None or age > oldest_age:
            oldest, oldest_age = rec.get("id"), age
    return {"pending": n, "oldest_age_days": oldest_age,
            "oldest": oldest, "by_scope": by_scope}


def wake_pending(rec, pol=None, now=None, rows=None):
    """A proposal the policy will NOT auto-apply must never vanish silently.

    Measured 2026-12-30: `approvals.kinds.proposals: required`, eight pending
    registry proposals 13 days old, and no surface ever told anyone they were
    waiting. When the policy is 'required' the operator is reached through the
    EXISTING notice seam — `events.publish` (the SSE feed) plus
    `telegram.notify_operator` for a paired chat — carrying the count of the OTHER
    pending proposals and the oldest one's age, so ONE decision can clear the
    backlog instead of one card per silent item. Returns the backlog dict.
    """
    pol = approval_kind("proposals") if pol is None else pol
    rec = rec or {}
    backlog = pending_backlog(now=now, exclude=str(rec.get("id") or ""), rows=rows)
    out = dict(backlog)
    out["policy"] = pol or ""
    if pol != "required":
        return out
    line = ("improvement proposal %s (%s) is waiting for a decision — %d other "
            "pending, oldest %s day(s)" % (rec.get("id"), rec.get("scope") or "?",
                                           backlog["pending"],
                                           backlog["oldest_age_days"]))
    out["notice"] = line
    try:
        from longrun.core import events as _events
        _events.publish("improve.proposal_waiting", id=rec.get("id"),
                        scope=rec.get("scope"), pending=backlog["pending"],
                        oldest_age_days=backlog["oldest_age_days"],
                        by_scope=backlog["by_scope"], summary=line)
    except Exception:  # noqa: BLE001 — the wake-up must never break a proposal
        pass
    try:
        from longrun.core import telegram as _tg
        out["telegram"] = bool(_tg.notify_operator(line))
    except Exception:  # noqa: BLE001 — no channel is not an error
        out["telegram"] = False
    return out


def clear_decided():
    """Delete DECIDED proposals from the store; pending ones are kept.

    11470fa4b9b7: the panel listed decided proposals forever and nothing could remove them
    (operator: "pending proposal che è? non si annulla mai, rimarrà per sempre
    così?"). The audit ledger already records every proposal and every decision,
    so the JSON file is redundant history — removed on request, never silently.
    """
    removed, kept = 0, 0
    try:
        names = sorted(os.listdir(PROPOSAL_DIR))
    except OSError:
        return {"ok": True, "removed": 0, "kept": 0}
    for fn in names:
        if not fn.endswith(".json"):
            continue
        rec = get_proposal(fn[:-5])
        if not rec:
            continue
        if rec.get("status") == "pending":
            kept += 1
            continue
        try:
            os.remove(os.path.join(PROPOSAL_DIR, fn))
            removed += 1
        except OSError:
            pass
    try:
        ledger_add("proposals_cleared", removed=removed, kept=kept)
    except Exception:  # noqa: BLE001 — the audit must never break the cleanup
        pass
    return {"ok": True, "removed": removed, "kept": kept}


def dedupe_proposals(rows):
    """One proposal per (scope, content); a pending duplicate wins over decided.

    The improvement panel is a signal, not a flood, but hiding a still-actionable
    proposal behind a denied copy made the panel disagree with the approval inbox.
    """
    bucket = {}
    for rec in rows or []:
        key = (rec.get("scope"), str(rec.get("content") or "").strip())
        prev = bucket.get(key)
        if prev is None or (rec.get("status") == "pending"
                            and prev.get("status") != "pending"):
            bucket[key] = rec
    return sorted(bucket.values(), key=lambda r: r.get("ts", 0), reverse=True)


def diff_preview(rec):
    """What APPROVING this proposal would actually write, as a unified diff.

    project/global rules are append-writes to a known file, so we can show the
    exact patch BEFORE the human decides (the WebUI renders it). A skill
    proposal is not applied on disk (JAG-128B deferred), so we say so instead of
    pretending. Never raises.
    """
    import difflib
    rec = rec or {}
    scope = rec.get("scope")
    content = str(rec.get("content") or "")
    if scope == "matrix":
        # A learned bundle is applied by the Matrix owner; the preview is its
        # own exact diff (one line per file), never a rules-file approximation.
        from longrun.core import matrix
        return matrix.preview_learning(rec.get("artifacts") or [])
    if scope == "prompt":
        delta = rec.get("delta") or {}
        anchor = str(delta.get("anchor") or "")
        try:
            with open(PROMPT_PATH, encoding="utf-8", errors="replace") as f:
                cur = f.read()
        except OSError:
            cur = ""
        if not anchor or cur.count(anchor) != 1:
            return {"applies": False, "path": PROMPT_PATH, "diff": "", "added": 0,
                    "note": "the prompt anchor does not occur exactly once"}
        new = cur.replace(anchor, str(delta.get("replacement") or ""), 1)
        diff = list(difflib.unified_diff(cur.splitlines(), new.splitlines(),
                                         fromfile=PROMPT_PATH + " (current)",
                                         tofile=PROMPT_PATH + " (after approve)",
                                         lineterm=""))
        return {"applies": True, "path": PROMPT_PATH, "diff": "\n".join(diff),
                "added": sum(1 for l in diff
                             if l.startswith("+") and not l.startswith("+++")),
                "note": ""}
    if scope not in ("project", "global"):
        return {"applies": False, "path": "", "diff": "", "added": 0,
                "note": "scope %r is not applied on approve" % scope}
    try:
        from longrun.memory import rules
        path = (rules.global_rules_path() if scope == "global"
                else rules.project_rules_path(rec.get("ws") or rules.get_workspace()))
    except Exception:  # noqa: BLE001 — a preview must never raise
        return {"applies": False, "path": "", "diff": "", "added": 0,
                "note": "rules module unavailable"}
    if scope == "project":
        ws = rec.get("ws") or rules.get_workspace()
        if not rules.project_rules_path_is_local(ws):
            return {"applies": False, "path": path, "diff": "", "added": 0,
                    "note": "project rules path resolves outside workspace"}
        cur = rules.read_project_rules(ws)
    else:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                cur = f.read()
        except OSError:
            cur = ""
    sep = "" if (cur.endswith("\n") or not cur) else "\n"
    new = cur + sep + content
    diff = list(difflib.unified_diff(cur.splitlines(), new.splitlines(),
                                     fromfile=path + " (current)",
                                     tofile=path + " (after approve)",
                                     lineterm=""))
    return {"applies": True, "path": path, "diff": "\n".join(diff),
            "added": sum(1 for l in diff if l.startswith("+") and not l.startswith("+++"))}


def abstract_draft(proposal_dir, model=None):
    """Name the capability a mined draft's sequence IS, and record it (EV-22).

    The operator-facing door (`improve{action:"abstract"}`) and the background
    pass share `skills_miner.abstract`; this wrapper only reads the draft's pattern
    and refuses anything that is not a draft.
    """
    from longrun.util import skills_miner
    prop_path = os.path.join(str(proposal_dir), "proposal.json")
    if not os.path.isfile(prop_path):
        return {"ok": False, "compact": False,
                "error": "not a draft: no proposal.json in %s" % proposal_dir}
    try:
        with open(prop_path, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError) as e:
        return {"ok": False, "compact": False, "error": "unreadable draft: %s" % e}
    pattern = [str(x) for x in ((rec or {}).get("pattern") or [])]
    return skills_miner.abstract(pattern, support=int((rec or {}).get("support") or 0),
                              draft=str(proposal_dir), model=model)


def evolve_once(note="", allow_code=None):
    """Stage 2 over every repeated pattern -> one report per pattern.

    d76702ab754e: this body was written TWICE — here (inside `mine_once(evolve=True)`) and
    again in the `improve` tool's `action=evolve` branch, so "what does evolve do?"
    had two answers that could drift (the tool also published one SSE event per
    pattern, which is why the loop looked different). Both now run this one flow and
    differ only in what they do with the reports. `note` is accepted for signature
    parity with `mine_once` (the history miner signs its own drafts).

    EV-13: evolve's CODE arm. The skill pipeline stays as it was (a declarative
    procedure, verified and archived); a GREEN pattern is also turned into a Matrix
    tool, which is the executable half the miner never had. Bounded by
    `forge_per_run` and switchable with `forge_on_evolve`, because one evolve pass
    must never flood `src/Matrix`; a refused/red forge is recorded on the report
    and never fails the run.

    EV-17: who authorises the CODE. `allow_code=True` means a human already
    approved THIS run (the `improve{evolve}` call is a gated tool), so the tool is
    forged, tested and verified in place. Otherwise the `matrix` approval policy
    decides: 'auto' forges the same way, 'required' (the default when unset) opens
    a PENDING `matrix` proposal carrying the exact bundle (kind/name/content/sha256)
    — the module lands only when `improve.decide` approves it, which runs
    `matrix.apply_learning` and hot-loads it — and 'denied' writes nothing. The
    background end-of-turn pass therefore can never put code in the live zone on
    its own.
    """
    from longrun.util import skills_miner
    c = skills_miner.cfg()
    out = DRAFT_DIR
    reports = []
    # The INSTALL bound (SE-3, `01a7e757c467`): `forge_per_run` has bounded the code arm
    # since EV-13, but the skill arm grew one installed skill per green pattern,
    # so a single pass could fill `skills/created/` to its 25-skill cap (91
    # candidates measured live 2026-11-14). One pass now installs at most
    # `promote_per_run`; the remaining candidates stay verified drafts for the
    # next pass.
    try:
        pcap = max(0, int(c.get("promote_per_run") or 0))
    except (TypeError, ValueError):
        pcap = 1
    installed = 0
    # OCM (2026-11-14): mine with the outcome and the purpose of the runs the
    # sequences came from — one aligned split, never reconstructed here.
    _seqs, _ocs, _pps = skills_miner.history_split()
    _tss = skills_miner.history_ts()          # I-1: recency tiebreak for the ranking
    for cand in skills_miner.mine(_seqs, c, outcomes=_ocs, purposes=_pps, times=_tss):
        if installed >= pcap:
            break
        # I-3 (2026-11-23): the pass already installed this habit on an earlier
        # turn. Re-drafting/re-synthesizing/re-verifying it spent a sandbox run to
        # rediscover a skill that is live, and `promote` could only refuse it as a
        # clobber. The report says so instead of hiding the pattern.
        pattern = [str(x) for x in (cand.get("pattern") or [])]
        if skills_miner.skill_installed(pattern, c=c):
            reports.append({"pattern": pattern,
                            "support": int(cand.get("support") or 0),
                            "green": True, "rel": "", "dir": "",
                            "skipped": "already installed"})
            continue
        # `promote_per_run: 0` means "keep mining, install nothing" — the same
        # reading `forge_per_run: 0` has for the code arm, so the pass still
        # drafts and verifies instead of silently doing nothing at all.
        rep = skills_miner.pipeline(cand["pattern"], out, cand["support"], c=c,
                                  promote_if_green=pcap > 0,
                                  # Bug hunt 2026-11-23 (F-004): carry the purpose
                                  # `mine()` derived from the runs' stated purposes.
                                  # Without it the automatic path installed a skill
                                  # whose `purpose` was empty even when every run
                                  # behind it had said what it was for — while the
                                  # `scan()` path recorded it. A skill nobody can
                                  # state the purpose of is un-addressable for the
                                  # agent that must choose it.
                                  purpose=cand.get("purpose") or "")
        arc = rep.get("archived")
        if isinstance(arc, dict) and arc.get("ok"):
            installed += 1
        rel = arc.get("rel") or arc.get("path") if isinstance(arc, dict) else (
            arc if isinstance(arc, str) else "")
        reports.append({"pattern": cand["pattern"],
                        "support": int(cand.get("support") or 0),
                        "green": bool((rep.get("verify") or {}).get("green")),
                        "rel": rel or "",
                        "dir": str(rep.get("dir") or "")})
    if c.get("forge_on_evolve"):
        try:
            cap = max(0, int(c.get("forge_per_run") or 0))
        except (TypeError, ValueError):
            cap = 1
        try:
            acap = max(0, int(c.get("abstract_per_run") or 0))
        except (TypeError, ValueError):
            acap = 1
        mode = "auto" if allow_code else (approval_kind("matrix") or "required")
        done = 0
        named = 0
        for r in reports:
            if done >= cap:
                break
            if not r.get("green") or not r.get("dir"):
                continue
            # EV-22: name the capability BEFORE writing it as one. ONE bounded
            # single-shot call decides whether the repeat MEANS something; a
            # "not a capability" verdict spends the abstraction bound, not the
            # forge bound, and leaves src/Matrix untouched. A dead model is
            # fail-open: `ok: False` with `compact: True`, so the lane still runs.
            if c.get("abstract_on_evolve") and named < acap:
                named += 1
                ab = skills_miner.abstract(
                    r.get("pattern") or [], support=r.get("support") or 0,
                    draft=r["dir"], model=str(c.get("abstract_model") or "") or None)
                r["abstract"] = {k: ab.get(k) for k in ("ok", "compact", "name",
                                                       "namespace", "goal", "why",
                                                       "error")}
                if ab.get("ok") and not ab.get("compact"):
                    r["matrix"] = {"ok": False,
                                   "skipped": "not a capability: %s"
                                   % (ab.get("why") or ab.get("goal")
                                      or "the model saw no capability in the repeat")}
                    continue
            ab_ns = str((r.get("abstract") or {}).get("namespace") or "")
            # An earlier pass may have forged this pattern already. Re-forging is
            # refused as a clobber, which is not an error: it is work already done.
            # Ask the ONE naming owner rather than guessing the module path.
            tpath, _tns = skills_miner.forge_target(r.get("pattern") or [], ab_ns)
            if os.path.isfile(tpath):
                r["matrix"] = {"ok": True, "skipped": "already forged",
                               "matrix_tool": os.path.basename(tpath)[:-3]}
                continue
            if mode == "denied":
                r["matrix"] = {"ok": False, "denied": "matrix code is DENIED by "
                              "policy (Settings ▸ Tools & approvals ▸ matrix)"}
                continue
            # 2026-11-29 (operator, on the `improve.matrix` card): the SAME mined
            # sequence was proposed twice within 30 s under two different forged names
            # (the abstraction step renames freely, so only the module path deduped) —
            # denying one left an identical twin pending. The PATTERN is the identity:
            # ask the store first, whatever the previous status, so a denied sequence is
            # not offered again on the next pass. A DENIED POLICY still reports itself.
            sig = " \u2192 ".join(str(x) for x in (r.get("pattern") or []))
            prev = next((p for p in list_proposals()
                         if p.get("scope") == "matrix" and sig
                         and sig in str(p.get("content") or "")), None)
            if prev is not None:
                r["matrix"] = {"ok": True, "skipped": "already proposed (%s)"
                               % (prev.get("status") or "?")}
                continue
            if mode == "auto":
                fr = skills_miner.forge_from_draft(r["dir"])
                r["matrix"] = {"ok": bool(fr.get("ok")),
                               "matrix_tool": fr.get("matrix_tool"),
                               "error": fr.get("error")}
                if fr.get("ok"):
                    done += 1
                continue
            # 'required': build the SAME bytes a forge would write and put them in
            # front of the operator. Nothing touches src/Matrix until the approval.
            # 2026-12-05 (operator, "ancora spuntano ste cose — solo cose intelligenti"):
            # a CARD must NAME a capability. The abstraction step is what decides the
            # repeat MEANS something and names it; when it did not run
            # (`abstract_on_evolve` off) or FAILED (a dead/limited model), the module is
            # labelled `learned_<raw-slug>` — the `improve.matrix` noise the operator kept
            # seeing. Fail CLOSED for the PROPOSAL only (the mining lane still installs
            # skills): no semantic name, no card.
            _abx0 = r.get("abstract") or {}
            if c.get("abstract_on_evolve") and not str(_abx0.get("goal") or "").strip():
                r["matrix"] = {"ok": False,
                               "skipped": "no semantic name: the abstraction step did not "
                                          "name this repeat as a capability%s"
                                          % ((" (%s)" % (_abx0.get("error")
                                             or _abx0.get("why"))) if (_abx0.get("error")
                                             or _abx0.get("why")) else "")}
                continue
            bnd = skills_miner.forge_bundle(r["pattern"], support=r.get("support") or 0,
                                          draft=r["dir"], name=ab_ns)
            if not bnd.get("ok"):
                r["matrix"] = {"ok": False, "error": bnd.get("error")}
                continue
            # The card must say WHAT the tool would do, not only repeat the raw tools:
            # the abstraction step already named a goal/why — print them (the operator,
            # 2026-11-29: "è davvero utile? la card non dice niente").
            _abx = r.get("abstract") or {}
            _goal = str(_abx.get("goal") or "").strip()
            _why = str(_abx.get("why") or "").strip()
            rec = propose(
                "matrix",
                (("Tool %s: %s. " % (bnd["matrix_tool"], _goal)) if _goal
                 else ("Matrix tool %s. " % bnd["matrix_tool"]))
                + "Mined from a repeated sequence %s (support \u00d7%d).%s Approving "
                  "writes the module and hot-loads it; denying leaves the zone untouched."
                % (sig, r.get("support") or 0,
                   (" Why now: " + _why + ".") if _why else ""),
                reason="self-evolve: green pattern from the mining lane",
                origin="mining", artifacts=bnd["artifacts"])
            r["matrix"] = {"ok": True, "proposed": rec.get("id"),
                           "matrix_tool": bnd["matrix_tool"],
                           "sha256": bnd["sha256"]}
            done += 1
    return reports


def mine_once(note="", evolve=False):
    """Mine the recorded tool sequences and return the drafted proposal paths.

    JAG-447: the cross-trajectory abstraction step (selfevolve), triggered by the
    end-of-turn improvement pass on a HIGH-SIGNAL turn. JAG-451: when `evolve` is
    True (the `skills: auto` policy), each repeated pattern also runs stage 2
    (synth + verify in sandbox + promote) so ONLY verified skills get installed.
    Never raises.
    """
    try:
        from longrun.util import skills_miner
        out = DRAFT_DIR
        # 2a1814818420: sweep before mining, for BOTH callers (tool and end-of-turn pass).
        sweep_drafts()
        if not evolve:
            # 2026-12-10: the brake. A draft-only pass above the cap writes
            # nothing and says so in the ledger; `evolve` is exempt because its
            # verify+archive step drains the store it fills.
            total = int(list_drafts(limit=1).get("total") or 0)
            if total >= DRAFT_CAP:
                try:
                    ledger_add("mine_capped", origin="mining",
                               drafts=total, cap=DRAFT_CAP)
                except Exception:  # noqa: BLE001 — a ledger hiccup must not mine anyway
                    pass
                return []
            return skills_miner.mine_history(out, note=note) or []
        return [r["rel"] for r in evolve_once(note) if r["rel"]]
    except Exception:  # noqa: BLE001 — mining must never break a turn
        return []


def _save(rec):
    # I-6 (2026-11-23): an APPROVED improvement names the harness field it edits,
    # in the adapter vocabulary of arXiv:2611.25380 — metadata only, so a Matrix
    # bundle never copies its bytes into the proposal record. One `adapter` ledger
    # row is what `domain_adapter.history()` reads back, so "which fields has the
    # loop changed?" is answerable without re-deriving it from prose.
    if rec.get("status") == "approved" and "adapter" not in rec:
        try:
            from longrun.harness import domain_adapter as _adapter
            got = _adapter.summary(rec)
            if got:
                rec["adapter"] = got
                ledger_add("adapter", origin=rec.get("origin", "agent"),
                           proposal=rec["id"], name=got["name"],
                           domain=got["domain"], field=got["fields"][0],
                           scope=rec.get("scope"))
        except Exception:  # noqa: BLE001 — metadata must never break a decision
            pass
    write_json(_path(rec["id"]), rec)
    return rec


def _reproduction_gate(rec):
    """The reproduce-or-revert rule (ITER-01 / R162).

    Source: Z. Wang et al., *VERSE: Verified Self-Evolving Optimizer for Agent
    Harnesses*, arXiv:2610.02616 (2026), §2.2 and App. B — a validation outcome
    that differs from the parent is rerun once and a change that does not
    reproduce is reverted to the parent's outcome; §4.4 measures 49% of 557
    outcome changes not reproducing on a rerun.

    Applies only when the proposal records an OUTCOME CHANGE, so a proposal with
    no such claim is unaffected. Returns None when the row may proceed, or the
    refusal dict when it may not.
    """
    exp = rec.get("experiment") or {}
    if exp.get("outcome_change") is None:
        return None
    if exp.get("reproduces") is True:
        return None
    rec["status"] = "reverted"
    rec["reverted_to"] = "parent"
    rec["revert_reason"] = ("outcome change did not reproduce on a rerun"
                            if exp.get("reproduces") is False
                            else "outcome change carries no reproduction evidence")
    saved = _save(rec)
    try:
        ledger_add("decide", origin=rec.get("origin", "agent"), scope=rec.get("scope"),
                   proposal=rec["id"], decision="reverted", reverted_to="parent")
    except Exception:  # noqa: BLE001 — the audit must never break a decision
        pass
    return {"ok": False, "error": "not-reproduced", "reverted_to": "parent", **saved}


def prediction_of(rec):
    """The falsifiable prediction a proposal carries, or None.

    One shape everywhere (AHE, arXiv:2604.25850): `experiment.prediction` is a
    dict naming `fixes` (the failure modes the edit expects to eliminate)
    and/or `risks` (the regressions it expects not to cause) — the same fields
    `harness_evolution.verify_prediction` judges. An empty dict is no
    prediction.
    """
    pred = ((rec or {}).get("experiment") or {}).get("prediction")
    if isinstance(pred, dict) and (pred.get("fixes") or pred.get("risks")):
        return pred
    return None


def _prediction_gate(rec):
    """AHE admission for automated self-edits: no prediction, no approval.

    Applies only to records `propose` stamped (`prediction_gate`) — the
    optimizer/janitor paths in the gated scopes. Legacy records predate the
    stamp and are grandfathered. Returns None when the row may proceed, or
    the refusal dict when it may not; the record stays pending and deniable,
    exactly like the harness-evidence refusal.
    """
    if not (rec or {}).get("prediction_gate"):
        return None
    if prediction_of(rec) is not None:
        return None
    return {"ok": False,
            "error": "self-edit proposal carries no falsifiable prediction "
                     "(experiment.prediction fixes/risks); approval is unavailable"}


def verify_predictions(limit=200):
    """Verify landed predictions against the NEXT records (the AHE closing half).

    For every APPROVED gated proposal still awaiting verification, the
    trajectory is what the store recorded AFTER its approval: the failure
    modes later proposals evidenced (`failures_seen`) and, among them, the
    ones recorded as still failing (`regressions`). The verdict comes from
    `harness_evolution.verify_prediction` — never from the proposer's own
    claim — and is written back onto the proposal record and the ledger. A
    proposal with no later record is left awaiting: zero observation
    verifies nothing.
    """
    from longrun.harness import harness_evolution
    rows = []
    proposals = list_proposals()
    for rec in proposals:
        if rec.get("status") != "approved" or not rec.get("prediction_gate"):
            continue
        if rec.get("prediction_verification"):
            continue
        pred = prediction_of(rec)
        if pred is None:
            continue
        since = float(rec.get("approved_at") or rec.get("ts") or 0)
        later = [p for p in proposals
                 if float(p.get("ts") or 0) > since and p.get("id") != rec.get("id")]
        if not later:
            continue
        seen, regressed = set(), set()
        for p in later:
            exp = p.get("experiment") or {}
            mode = str(exp.get("failure_mode") or "").strip()
            if not mode:
                continue
            seen.add(mode)
            if exp.get("still_failing"):
                regressed.add(mode)
        verdict = harness_evolution.verify_prediction(
            {"prediction": pred,
             "trial": {"recorded_trajectory": {"failures_seen": sorted(seen),
                                               "regressions": sorted(regressed)}}})
        rec["prediction_verification"] = {
            "outcome": verdict.get("outcome"), "verified": verdict.get("verified"),
            "refuted": verdict.get("refuted") or [], "based_on": len(later),
            "at": time.time()}
        rec["prediction_status"] = ("verified" if verdict.get("verified")
                                    else verdict.get("outcome"))
        _save(rec)
        try:
            ledger_add("prediction_verification", origin=rec.get("origin", "agent"),
                       scope=rec.get("scope"), proposal=rec["id"],
                       outcome=verdict.get("outcome"), based_on=len(later))
        except Exception:  # noqa: BLE001 — the audit must never break verification
            pass
        rows.append({"proposal": rec["id"], "outcome": verdict.get("outcome"),
                     "based_on": len(later)})
        if len(rows) >= limit:
            break
    return rows


def failure_audit():
    """Per-failure-mode audit across rounds (ITER-01 / R162, VERSE §3.1).

    One row per failure mode the proposal store has seen: how many rows were
    approved (the fix held), reverted (it did not reproduce), denied or are still
    pending, and how many still carried the failure after the round. Ordered by
    what still fails, then by mode.
    """
    modes = {}
    for rec in list_proposals():
        exp = rec.get("experiment") or {}
        mode = str(exp.get("failure_mode") or "").strip()
        if not mode:
            continue
        row = modes.setdefault(mode, {"failure_mode": mode, "approved": 0, "reverted": 0,
                                      "denied": 0, "pending": 0, "still_failing": 0})
        status = str(rec.get("status") or "")
        if status in ("approved", "reverted", "denied", "pending"):
            row[status] += 1
        if exp.get("still_failing"):
            row["still_failing"] += 1
    return sorted(modes.values(), key=lambda r: (-r["still_failing"], r["failure_mode"]))


def decide(pid, decision):
    """approve|deny. Only 'approve' on project/global writes (appends) the rules."""
    rec = get_proposal(pid)
    if not rec or rec.get("status") != "pending":
        return {"ok": False, "error": "proposal not found or not pending"}
    if decision == "deny":
        rec["status"] = "denied"
        saved = _save(rec)
        ledger_add("decide", origin=rec.get("origin", "agent"),
                   scope=rec.get("scope"), proposal=rec["id"], decision="deny")
        return {"ok": True, **saved}
    if decision != "approve":
        return {"ok": False, "error": "decision must be approve|deny"}
    # ITER-01 / R162: an outcome change counts only if it reproduced on a rerun.
    gate = _reproduction_gate(rec)
    if gate is not None:
        return gate
    # AHE prediction gate (2026-12-25): an automated self-edit (optimizer /
    # janitor, gated scopes) is admitted only with its falsifiable prediction.
    gate = _prediction_gate(rec)
    if gate is not None:
        return gate
    if rec.get("prediction_gate") and prediction_of(rec) is not None:
        # The landing half of the loop: the prediction now awaits the NEXT
        # round's records; `verify_predictions` closes it. Stamped in memory
        # here — the apply branches below persist it only on success.
        rec["prediction_status"] = "awaiting-verification"
        rec["approved_at"] = time.time()
    if rec.get("origin") == "harness":
        # H2R-3: a harness proposal may be approved only when it carries the
        # matched-run evidence that produced it. Legacy entries (and any entry
        # whose evidence does not bind two clean runs of distinct packages) stay
        # visible and deniable, but approval never applies unprobed text.
        exp = rec.get("experiment") or {}
        runs = exp.get("runs") or []
        verified = (exp.get("verified") is True and bool(exp.get("snapshot_digest"))
                    and len(runs) == 2
                    and all(r.get("cleanup_verified") is True for r in runs)
                    and len({r.get("run_id") for r in runs}) == 2
                    and len({r.get("digest") for r in runs}) == 2
                    and exp.get("snapshot_digest") in {r.get("digest") for r in runs})
        if not verified:
            return {"ok": False, "error": "harness proposal has no verified matched "
                    "experiment; approval is unavailable"}
    if rec.get("scope") == "matrix":
        # A learned Matrix bundle is evidence-bound AND hash-bound: the runs must
        # show an improvement, and the bytes written are the bytes approved.
        exp = rec.get("experiment") or {}
        if rec.get("origin") == "harness" and exp.get("contrast") != "improved":
            return {"ok": False, "error": "a Matrix bundle needs an improved contrast"}
        artifacts = rec.get("artifacts") or []
        if not artifacts:
            return {"ok": False, "error": "this Matrix proposal carries no artifact bundle"}
        from longrun.core import matrix
        applied = matrix.apply_learning(artifacts)
        if not applied.get("ok"):
            return {"ok": False, "error": applied.get("error") or "Matrix apply refused",
                    "failed": applied.get("failed")}
        rec["status"] = "approved"
        rec["installed_to"] = ", ".join(applied.get("installed") or [])
        saved = _save(rec)
        try:
            ledger_add("decide", origin=rec.get("origin", "agent"), scope="matrix",
                       proposal=rec["id"], decision="approve",
                       artifact_count=len(artifacts), path=rec["installed_to"])
        except Exception:  # noqa: BLE001 — the audit must never break a decision
            pass
        _capability_note(rec, sha256=str((artifacts[0] or {}).get("sha256") or ""),
                         path=rec.get("installed_to") or "")
        return {"ok": True, **saved, "installed_to": rec["installed_to"]}
    if rec.get("scope") == "skill":
        # c4da2b318a5b: a skill can arrive as CONTENT too (a harness editor writes one
        # SKILL.md and the matched run tested exactly those bytes). Same rule as
        # the Matrix bridge — the bytes approved are the bytes installed — with
        # one installer (`skills.install_skill_file`), so there is no second path
        # into the skill set.
        artifacts = rec.get("artifacts") or []
        if artifacts:
            import hashlib
            import shutil
            from longrun.memory import skills as skills_mod
            # ATOM-1 (RSI round 1, 2026-11-23): validate the WHOLE bundle before
            # the first write. The Matrix branch of this same decision already
            # promises that "a partial or broken artifact never becomes live"; the
            # skill branch used to install one artifact per loop iteration, so a
            # failure on the second left the first live while the proposal stayed
            # pending — a self-improvement that is half installed and half refused.
            plan, targets = [], set()
            for art in artifacts:
                target = str((art or {}).get("target") or "")
                parts = target.split("/")
                if (len(parts) != 4 or parts[0] != "skills"
                        or parts[3] != "SKILL.md" or not parts[1] or not parts[2]
                        or any(p in (".", "..") or "\\" in p for p in parts[:3])):
                    return {"ok": False, "failed": [art.get("name")],
                            "error": "a skill artifact must target "
                            "skills/<category>/<name>/SKILL.md (got %r)" % target}
                cat = str(parts[1]).strip().lower()
                nm = str(parts[2]).strip().lower()
                if (cat, nm) in targets:
                    return {"ok": False, "failed": [art.get("name")],
                            "error": "two skill artifacts target the same skill "
                                     "(%s/%s) — one install cannot be half a bundle"
                                     % (cat, nm)}
                targets.add((cat, nm))
                content = str((art or {}).get("content") or "")
                digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
                if digest != str((art or {}).get("sha256") or ""):
                    return {"ok": False, "failed": [art.get("name")],
                            "error": "skill artifact %r changed since the experiment"
                                     % (art.get("name"),)}
                folder = os.path.join(skills_mod.SKILLS_DIR, cat, nm)
                if os.path.exists(folder):
                    return {"ok": False, "failed": [art.get("name")],
                            "error": "target already exists: %s — the bundle is "
                                     "refused before anything is written" % folder}
                plan.append((cat, nm, content, target))
            installed, created, failing = [], [], ""
            try:
                for cat, nm, content, target in plan:
                    made = skills_mod.install_skill_file(cat, nm, content)
                    if not made.get("ok"):
                        failing = nm
                        raise RuntimeError(made.get("error") or "skill install refused")
                    installed.append(made.get("path") or target)
                    created.append(str(made.get("path") or ""))
            except Exception as exc:  # noqa: BLE001 — roll back, then answer
                for folder in reversed(created):
                    if not folder:
                        continue
                    try:
                        shutil.rmtree(folder, ignore_errors=True)
                        os.rmdir(os.path.dirname(folder))
                    except OSError:
                        pass
                try:
                    skills_mod.list_skills(reload=True)
                except Exception:  # noqa: BLE001 — a cache refresh must not mask
                    pass
                left = [p for p in created if p and os.path.exists(p)]
                out = {"ok": False, "failed": [failing] if failing else [],
                       "error": "skill bundle not installed: %s — the artifacts "
                                "written before it were rolled back" % exc}
                if left:
                    out["left"] = left
                return out
            rec["status"] = "approved"
            rec["installed_to"] = ", ".join(installed)
            saved = _save(rec)
            try:
                ledger_add("decide", origin=rec.get("origin", "agent"), scope="skill",
                           proposal=rec["id"], decision="approve",
                           artifact_count=len(artifacts), path=rec["installed_to"])
            except Exception:  # noqa: BLE001 — the audit must never break a decision
                pass
            _capability_note(rec, sha256=str((artifacts[0] or {}).get("sha256") or ""),
                             path=rec.get("installed_to") or "")
            return {"ok": True, **saved, "installed_to": rec["installed_to"]}
        # ad35cd6329db: approving a skill draft is a REAL install, not a lie. The draft
        # must pass the sandbox check (`check.py`, generated by selfevolve) and
        # then be archived under skills/<category>/ by the same promote() the
        # automatic path uses — one write-gate for both (no second truth).
        draft = str(rec.get("target_path") or "")
        if not draft or not os.path.isdir(draft):
            return {"ok": False,
                    "error": "the drafted skill folder is missing (%s) — nothing to install" % draft}
        from longrun.util import skills_miner
        try:
            # c24e39182629: the synth-if-missing step has ONE owner (`ensure_check`), so
            # this path and the tool's verify action cannot drift apart.
            ready = skills_miner.ensure_check(draft)
            if not ready.get("ok"):
                return {"ok": False, "error": ready.get("error") or "draft is not verifiable"}
            rep = skills_miner.verify(draft)
            if not rep.get("green"):
                return {"ok": False, "verify": rep,
                        "error": "skill not verified: the sandbox check failed — "
                                 + str(rep.get("output") or "")[-300:]}
            pr = skills_miner.promote(draft, human=True,
                                    purpose=str(rec.get("content") or ""),
                                    supersede=True)
            if not pr.get("ok"):
                return {"ok": False, "verify": rep, "error": pr.get("error") or "promotion refused"}
        except Exception as e:  # noqa: BLE001 — a decision must answer, not crash
            return {"ok": False, "error": "skill install failed: %s" % e}
        rec["status"] = "approved"
        rec["installed_to"] = pr.get("rel") or ""
        saved = _save(rec)
        try:
            ledger_add("decide", origin=rec.get("origin", "agent"),
                       scope=rec.get("scope"), proposal=rec["id"], decision="approve",
                       path=rec.get("installed_to") or "")
        except Exception:  # noqa: BLE001 — the audit must never break a decision
            pass
        _capability_note(rec, path=rec.get("installed_to") or "")
        return {"ok": True, **saved, "installed_to": rec.get("installed_to")}
    if rec.get("scope") == "registry":
        # S1 (2026-11-15): a local-optimizer proposal changes ONE registry row.
        # The write goes through the registry owner (`apply_delta` -> the sparse
        # overlay), never `config/tools.yaml`, so a rejected proposal leaves the
        # registry byte-identical and an approved one changes exactly one row.
        from longrun.tools import registry
        applied = registry.apply_delta(rec.get("delta") or {})
        if not applied.get("ok"):
            return {"ok": False, "error": applied.get("error") or "registry apply refused"}
        rec["status"] = "approved"
        rec["installed_to"] = applied.get("overlay") or ""
        saved = _save(rec)
        try:
            ledger_add("decide", origin=rec.get("origin", "agent"), scope="registry",
                       proposal=rec["id"], decision="approve",
                       path=rec.get("installed_to") or "",
                       target=applied.get("target"), field=applied.get("field"))
        except Exception:  # noqa: BLE001 — the audit must never break a decision
            pass
        _capability_note(rec, path=rec.get("installed_to") or "")
        return {"ok": True, **saved, "applied": applied}
    if rec.get("scope") == "prompt":
        # GAP-B (2026-12-25): a prompt delta is an EXACT-ANCHOR replacement in
        # the ONE policy file — the bytes approved are the bytes written. The
        # anchor must occur exactly once and, when the proposal recorded the
        # file's digest, the file must not have moved since; a stale or
        # ambiguous anchor is refused, never fuzzy-matched.
        import hashlib
        delta = rec.get("delta") or {}
        anchor = str(delta.get("anchor") or "")
        replacement = str(delta.get("replacement") or "")
        if not anchor or anchor == replacement:
            return {"ok": False, "error": "a prompt proposal needs a delta with "
                    "a non-empty anchor and a different replacement"}
        try:
            with open(PROMPT_PATH, encoding="utf-8") as f:
                cur = f.read()
        except OSError as exc:
            return {"ok": False, "error": "prompt file unreadable: %s" % exc}
        if delta.get("base_sha256") and hashlib.sha256(
                cur.encode("utf-8")).hexdigest() != str(delta["base_sha256"]):
            return {"ok": False, "error": "the prompt file changed since the "
                    "proposal; the delta is stale"}
        if cur.count(anchor) != 1:
            return {"ok": False, "error": "the prompt anchor occurs %d times "
                    "(need exactly 1)" % cur.count(anchor)}
        _write_atomic(PROMPT_PATH, cur.replace(anchor, replacement, 1))
        rec["status"] = "approved"
        rec["installed_to"] = PROMPT_PATH
        saved = _save(rec)
        try:
            ledger_add("decide", origin=rec.get("origin", "agent"), scope="prompt",
                       proposal=rec["id"], decision="approve", path=PROMPT_PATH)
        except Exception:  # noqa: BLE001 — the audit must never break a decision
            pass
        _capability_note(rec, path=PROMPT_PATH)
        return {"ok": True, **saved, "installed_to": PROMPT_PATH}
    if rec["scope"] in ("project", "global"):
        from longrun.memory import rules
        applied = rules.append(rec["scope"], rec["content"], ws=rec.get("ws"))
        if not applied.get("ok"):
            return {"ok": False,
                    "error": applied.get("error") or "rules append refused"}
    rec["status"] = "approved"
    saved = _save(rec)
    try:
        ledger_add("decide", origin=rec.get("origin", "agent"),
                   scope=rec.get("scope"), proposal=rec["id"], decision="approve",
                   path=diff_preview(rec).get("path", ""))
    except Exception:  # noqa: BLE001 — the audit must never break a decision
        pass
    _capability_note(rec, path=diff_preview(rec).get("path", ""))
    return {"ok": True, **saved}
