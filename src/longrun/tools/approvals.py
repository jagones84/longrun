#!/usr/bin/env python3
"""Longrun approval gates — per-action approval queue with HITL wait.

Every sensitive tool action creates a record here. Outcomes:
  * auto_approved — matched a read-only auto-approve pattern (still recorded)
  * pending       — waiting for a human decision (WebUI / phone / MCP)
  * approved      — a human approved it
  * denied        — a human denied it, or hard-deny policy
  * expired       — nobody decided within approvals.timeout_secs

The queue is durable (data/approvals.json) so decisions survive a restart.
"""

import hashlib
import json
import os
import threading
import time
import uuid

from longrun.tools import registry
from longrun.util import paths
from longrun.util.fswrite import write_json

# JAG-533: approvals are user state, so they live in the data home.
DATA_DIR = paths.DATA_DIR
# Distinct file name: another harness build may own data/approvals.json.
PATH = os.environ.get("LONGRUN_APPROVALS",
                      os.path.join(DATA_DIR, "approvals-v02.json"))

_lock = threading.RLock()
_events = {}      # id -> threading.Event (wake a waiting run on decision)
_store = None     # {"approvals": [...]}

#: DR-O: how many DECIDED records the store keeps (`approvals.max_records`).
#: Pending records do not count — a pending one is a human still being asked and
#: is never evicted (see `_trim`).
DEFAULT_MAX_RECORDS = 500


def _max_records():
    """The store cap, read from config; a bad value falls back, never crashes."""
    try:
        cap = int((registry.load_config().get("approvals") or {}).get("max_records")
                  or DEFAULT_MAX_RECORDS)
    except (TypeError, ValueError, AttributeError):
        return DEFAULT_MAX_RECORDS
    return cap if cap > 0 else DEFAULT_MAX_RECORDS


#: autodebug 20270102-0545: a PENDING approval that SUSPENDED a standing
#: auto-approval (`untrusted content in proposing context`) used to be written
#: with `expires_at: null`, so an ignored card sat in the inbox for ever (the
#: live row had been pending 11 days) and the operator's `pending_total` never
#: returned to zero. Such a card now carries a deadline.
DEFAULT_PENDING_TTL_DAYS = 7
_SUSPENDED_MARK = "standing auto-approval suspended"


def _pending_ttl_secs():
    """Lifetime of a suspended pending approval, from config (0 disables it)."""
    try:
        days = float((registry.load_config().get("approvals") or {})
                     .get("pending_ttl_days", DEFAULT_PENDING_TTL_DAYS))
    except (TypeError, ValueError, AttributeError):
        days = DEFAULT_PENDING_TTL_DAYS
    return days * 86400.0 if days > 0 else 0.0


def _is_suspended(reason):
    """True when the record exists because a standing auto-approval was SUSPENDED."""
    return _SUSPENDED_MARK in str(reason or "").lower()


def _pending_deadline(rec, ttl=None):
    """The epoch deadline of a PENDING record, or None when it never expires.

    An explicit `expires_at` wins (the caller asked for a deadline). A LEGACY
    suspended row (written before the TTL existed, `expires_at: null`) is judged
    from its own `ts`: its clock started when it was written, so an old card
    resolves itself on the next read instead of needing a hand edit of the
    store. A plain pending question to the operator has NO deadline — the
    operator may answer it whenever.

    `ttl` is passed by `expire_stale`, which reads the config ONCE for the whole
    sweep (evolve.review 2027-01-02: per-record config reads inside the loop).
    """
    if str(rec.get("status")) != "pending":
        return None
    exp = rec.get("expires_at")
    if exp is not None:
        try:
            return float(exp)
        except (TypeError, ValueError):
            return None
    if not _is_suspended(rec.get("reason")):
        return None
    try:
        ts = float(rec.get("ts") or 0.0)
    except (TypeError, ValueError):
        return None
    ttl = _pending_ttl_secs() if ttl is None else ttl
    return (ts + ttl) if (ts > 0 and ttl > 0) else None


def _expire_one(rec, now, ttl):
    """Flip ONE record past its deadline. Returns True when it changed."""
    dl = _pending_deadline(rec, ttl=ttl)
    if dl is None or now <= dl:
        return False
    rec["status"] = "expired"
    rec["decided_by"] = "timeout"
    rec["decided_ts"] = round(now, 3)
    if rec.get("expires_at") is None:
        rec["expires_at"] = round(dl, 3)
    return True


def expire_stale():
    """Flip every PENDING record past its deadline to `expired`. Returns the ids.

    One owner for the whole class: the read paths call it, so an ignored card
    leaves `pending` (and `pending_total`) with no timer and no human action.
    `_lock` is an RLock and `_persist` takes no lock of its own, so calling this
    from a reader that already holds the lock is safe.
    """
    now = time.time()
    ttl = _pending_ttl_secs()
    with _lock:
        store = _load()
        flipped = [rec.get("id") for rec in store["approvals"]
                   if _expire_one(rec, now, ttl)]
        if flipped:
            _persist()
    return flipped


def _trim(store, cap):
    """Bound the store WITHOUT ever dropping a pending request (DR-O).

    A pending record is a human still being asked: dropping it sets no event, so
    the caller waits until its timeout and the operator has nothing left to
    decide. The cap therefore bounds the DECIDED history only: those go first,
    oldest first, and when every record is pending the store grows past the cap
    instead (`clear()` and a decision are what shrink it). Returns the ids it
    dropped.
    """
    items = store["approvals"]
    overflow = sum(1 for r in items if r.get("status") != "pending") - int(cap)
    if overflow <= 0:
        return []
    dropped, keep = [], []
    for rec in items:
        if overflow > 0 and rec.get("status") != "pending":
            overflow -= 1
            if rec.get("id"):
                dropped.append(rec["id"])
            continue
        keep.append(rec)
    store["approvals"] = keep
    return dropped


def _note_trim(dropped, kept):
    """One event per trim: the history shrank, nothing live was lost."""
    try:
        from longrun.core import events

        events.publish("approvals.trimmed", dropped=dropped, kept=kept)
    except Exception:  # noqa: BLE001 — a log must never break the gate
        pass


def _load():
    global _store
    if _store is None:
        _store = {"approvals": []}
        try:
            with open(PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("approvals"), list):
                _store = data
            else:  # foreign / legacy format — archive it, never crash
                os.replace(PATH, PATH + ".legacy-%d" % int(time.time()))
        except (FileNotFoundError, json.JSONDecodeError, ValueError):
            pass
        _store.setdefault("approvals", [])
    return _store


def _persist():
    write_json(PATH, _load())


def _summarize(tool, args):
    if tool in ("shell", "shell.exec"):
        return str(args.get("command", ""))[:200]
    if tool in ("fs.read", "fs.write", "fs.edit"):
        return str(args.get("path", ""))[:200]
    if tool in ("git", "git.run"):
        return "git " + str(args.get("args", ""))[:180]
    if tool in ("http", "http.fetch", "browser", "browser.fetch"):
        return str(args.get("url", ""))[:200]
    return json.dumps(args, ensure_ascii=False)[:200]


def _digest(tool, args):
    """Canonical sha256 of the approved call (M4a).

    `sort_keys=True` so a reordered `args` dict is the SAME call; `default=str`
    so exotic values never crash the gate. The digest binds tool+args: a
    different call never matches, fail-closed.
    """
    try:
        canonical = json.dumps({"tool": tool, "args": args or {}},
                               sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        canonical = "%s|%s" % (tool, args)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def create(tool, args, run_id=None, decision="pending", reason="",
           uses_left=1, expires_at=None):
    """Record an approval request. decision: pending | auto_approved | denied.

    M4a: every record is a consumable mark — `uses_left` (default 1),
    `expires_at` (epoch seconds, default None) and the call `digest`.
    `turn_scope` (P2 canonical permission, Maka `rememberForTurn` direction)
    binds the grant to the run that requested it: multi-use inside that run
    IS the remember-for-this-turn semantic (via `uses_left`); another run
    cannot spend it. Extra fields are inert for old readers.

    DR-O: the store is bounded by `approvals.max_records`, but only DECIDED
    records are evicted — see `_trim`. The cap is read before the lock so the
    config lock and this lock are never nested.
    """
    cap = _max_records()
    with _lock:
        store = _load()
        if decision == "pending" and _is_suspended(reason):
            # the suspended path OWNS its lifetime: a caller-supplied expiry
            # cannot stretch a suspended card past the configured TTL (nor
            # expire it early). evolve.review 2027-01-02.
            _ttl = _pending_ttl_secs()
            if _ttl:
                expires_at = round(time.time() + _ttl, 3)
        rec = {
            "id": uuid.uuid4().hex[:10],
            "ts": round(time.time(), 3),
            "run_id": run_id,
            "turn_scope": run_id,
            "tool": tool,
            "args": args,
            "summary": _summarize(tool, args),
            "status": decision,
            "reason": reason,
            "decided_by": "policy" if decision != "pending" else None,
            "decided_ts": round(time.time(), 3) if decision != "pending" else None,
            "uses_left": uses_left,
            "expires_at": expires_at,
            "digest": _digest(tool, args),
            # Round 112 (arXiv:2611.19237): the audit chain is decision ->
            # generated call -> dispatch -> native effect. `create` owns the
            # call and `decide` owns the decision; the last two stay `None`
            # until `record_outcome` (the tool gate) or a refusal supplies
            # them. `None` is "not observed", never "did not happen".
            "dispatched": None,
            "effect": None,
        }
        store["approvals"].append(rec)
        dropped = _trim(store, cap)
        _persist()
        _events.setdefault(rec["id"], threading.Event())
        for _aid in dropped:
            _events.pop(_aid, None)   # no leaked Event for a record that is gone
        kept = len(store["approvals"])
    if dropped:
        _note_trim(len(dropped), kept)
    return rec


def consume(aid, tool, args, run_id=None):
    """Spend one use of a granted approval (M4a, Petri spent-condition).

    Returns (ok, message). Fail-closed: unknown id, non-approved status,
    past `expires_at`, digest mismatch (another call), exhausted
    `uses_left` (replayed approval), and — P2 run binding — a grant whose
    `turn_scope` names another run than the caller all deny. Legacy records
    without a digest skip verification but still single-use; callers that
    pass no run keep working (unbound legacy path). The decrement happens
    under `_lock`, so a double-consume race cannot double-spend.
    """
    with _lock:
        rec = get(aid)
        if rec is None:
            return False, "unknown approval id"
        if rec.get("status") != "approved":
            return False, "not approved (status=%s)" % rec.get("status")
        scope = rec.get("turn_scope")
        if (run_id is not None and scope is not None
                and str(scope) != str(run_id)):
            return False, "approval belongs to another run"
        exp = rec.get("expires_at")
        try:
            expired = exp is not None and float(time.time()) > float(exp)
        except (TypeError, ValueError):
            expired = False
        if expired:
            rec["status"] = "expired"
            rec["decided_by"] = "timeout"
            rec["decided_ts"] = round(time.time(), 3)
            _persist()
            return False, "expired"
        if rec.get("digest") is not None and rec.get("digest") != _digest(tool, args):
            return False, "call does not match the approved call"
        try:
            left = int(rec.get("uses_left", 1))
        except (TypeError, ValueError):
            left = 1
        if left <= 0:
            return False, "already spent"
        rec["uses_left"] = left - 1
        _persist()
        return True, "consumed (%d left)" % (left - 1)


def get(aid):
    with _lock:
        for r in _load()["approvals"]:
            if r["id"] == aid:
                # a record past its deadline is EXPIRED the moment anybody looks
                # at it: `decide`/`consume` can never act on a stale card even if
                # no inbox poll ran in between (evolve.review 2027-01-02).
                if _expire_one(r, time.time(), _pending_ttl_secs()):
                    _persist()
                return r
    return None


def list_all(status=None, limit=100):
    expire_stale()
    with _lock:
        items = list(_load()["approvals"])
    if status:
        items = [r for r in items if r["status"] == status]
    return items[-limit:][::-1]


def stats():
    expire_stale()
    with _lock:
        items = _load()["approvals"]
    out = {"total": len(items), "pending": 0, "approved": 0, "denied": 0,
           "auto_approved": 0, "expired": 0}
    for r in items:
        if r["status"] in out:
            out[r["status"]] += 1
    # HA-4 (lot H): the counters above say HOW MANY; they cannot say whether the
    # gate is still being read. The extra keys are additive — old readers keep
    # the five counters they already had.
    out.update(_fatigue(items))
    return out


#: HA-4 (lot H): the talk's measured habit — people accept ~93% of permission
#: requests and stop reading them. A tool needs this many HUMAN decisions before a
#: high accept rate means anything (below it, one approval is noise), and the rate
#: is the line the report draws.
RUBBER_STAMP_MIN = 10
RUBBER_STAMP_RATE = 0.9


def _fatigue(records):
    """Accept rate, median time-to-decision, per-tool split, rubber-stamped tools.

    Reads only what the gate already stores (`ts`, `decided_ts`, `tool`,
    `status`): no new write path, no second ledger. `None` means "not measurable
    yet" (no decision), never zero — a missing measurement is not a free pass.
    """
    decided = [r for r in records
               if r.get("status") in ("approved", "denied")]
    approved = sum(1 for r in decided if r.get("status") == "approved")
    waits = []
    for r in decided:
        try:
            waits.append(max(0.0, float(r["decided_ts"]) - float(r["ts"])))
        except (KeyError, TypeError, ValueError):
            continue
    waits.sort()

    def _median(values):
        if not values:
            return None
        mid = len(values) // 2
        if len(values) % 2:
            return round(values[mid], 3)
        return round((values[mid - 1] + values[mid]) / 2.0, 3)

    by_tool = {}
    for r in decided:
        name = str(r.get("tool") or "?")
        row = by_tool.setdefault(name, {"tool": name, "decisions": 0,
                                        "approved": 0, "denied": 0})
        row["decisions"] += 1
        row["approved" if r.get("status") == "approved" else "denied"] += 1
    tools = []
    for row in by_tool.values():
        row["accept_rate"] = round(row["approved"] / float(row["decisions"]), 3)
        tools.append(row)
    tools.sort(key=lambda x: (-x["decisions"], x["tool"]))
    rubber = [t for t in tools
              if t["decisions"] >= RUBBER_STAMP_MIN
              and t["accept_rate"] >= RUBBER_STAMP_RATE]
    return {
        "decisions": len(decided),
        "accept_rate": round(approved / float(len(decided)), 3) if decided else None,
        "median_decision_secs": _median(waits),
        "by_tool": tools,
        "rubber_stamped": [{"tool": t["tool"], "decisions": t["decisions"],
                            "accept_rate": t["accept_rate"]} for t in rubber],
    }


def _clip_reason(reason, limit=500):
    """Clip a stored reason on a WORD boundary, through the owner's helper.

    2026-12-08: a record written before `improve.clip` existed (or by another
    caller) can still carry the old mid-word cut (`... Thre`). The inbox asks the
    OWNER of the cap (`util.improve.clip`) instead of repeating the arithmetic, and
    falls back to the raw text if that import ever fails — a listing must render.
    """
    try:
        from longrun.util import improve as _imp
        return _imp.clip(reason, limit)
    except Exception:  # noqa: BLE001 — a broken import must not empty the inbox
        return str(reason or "")


def _improvement_view(proposal):
    """Shape one improvement proposal as an approval-queue entry.

    ad35cd6329db: a skill proposal is approvable too — approving verifies the draft in the
    sandbox and installs it under skills/<category>/ (see improve.decide). The
    queue said "skill apply is not implemented", which was a dead button, and the
    operator could not decide anything ("non posso approvare").
    """
    pid = str((proposal or {}).get("id") or "")
    scope = str((proposal or {}).get("scope") or "")
    status = str((proposal or {}).get("status") or "pending")
    draft = str((proposal or {}).get("target_path") or "")
    artifacts = (proposal or {}).get("artifacts") or []
    blocked = ""
    if scope == "skill" and status == "pending" and artifacts:
        # c4da2b318a5b: a harness-proposed skill travels as CONTENT (the bytes the matched
        # run tested), so there is no draft folder — and no block.
        pass
    elif scope == "skill" and status == "pending" and draft and not os.path.isdir(draft):
        blocked = "the drafted skill folder is gone — deny to clear this proposal"
    elif scope == "skill" and status == "pending" and not draft:
        blocked = "this proposal has no draft to install — deny to clear it"
    elif scope == "matrix" and status == "pending" and not artifacts:
        blocked = "this Matrix proposal carries no artifact bundle — deny to clear it"
    delta = (proposal or {}).get("delta") or {}
    # 2026-12-30: an undecided proposal must show HOW LONG it has waited and
    # whether it can still land. Eight registry proposals sat 13 days with no
    # age on any surface, and a stale anchor looked exactly like a live button.
    # The staleness rule has ONE owner (`improve.stale_reason`), never a copy here.
    age = 0.0
    stale = ""
    try:
        from longrun.util import improve as _imp_view
        age = _imp_view.age_days(proposal)
        stale = _imp_view.stale_reason(proposal) or ""
    except Exception:  # noqa: BLE001 — the inbox must render, never crash
        stale = ""
    if scope == "registry" and status == "pending" and delta and not stale:
        # 2026-11-17: an unusable registry delta must never be a live button. The
        # owner validator is asked here too, so a proposal that would drop rules
        # it never named (or names a rule that does not exist) is visibly blocked
        # instead of failing — or damaging — at click time.
        try:
            from longrun.tools import registry as _reg_view
            _derr = _reg_view.delta_error(delta)
        except Exception:  # noqa: BLE001 — the inbox must render, never crash
            _derr = ""
        if _derr:
            blocked = "this proposal cannot be applied: %s — deny it" % _derr
    if status == "pending" and stale:
        blocked = "%s — deny it" % stale
    # 2026-12-08: the row said `improve.registry`, which is NOT a verb the harness
    # has — the scope is `registry` and the DECISION is `improve.decide`
    # (`util/improve.py:decide`, reached by `POST /api/approvals/<id>`). The label
    # now names the call that actually settles this row.
    # `impact` is the ONE actionable line: what approving CHANGES, computed from the
    # same `live - remove + add` arithmetic `apply_delta` uses (`registry.delta_impact`).
    try:
        from longrun.tools import registry as _reg_impact
        impact = _reg_impact.delta_impact(delta) if delta else {}
    except Exception:  # noqa: BLE001 — the inbox must render, never crash
        impact = {}
    return {
        "id": "imp:" + pid,
        "ts": proposal.get("ts"),
        "run_id": None,
        "tool": "improve.decide",
        "args": {"proposal": pid, "scope": scope},
        "delta": delta,
        "impact": impact,
        # The full proposal text, so the operator can read what they decide on
        # (the 200-char summary is a headline, not the whole case).
        "detail": str(proposal.get("content") or "")[:4000],
        "summary": str(proposal.get("content") or "")[:200],
        "status": status,
        # 2026-12-08: the reason already travelled through `improve.clip` at
        # submission; clip again so a record written BEFORE that fix (or by another
        # caller) can never show a word cut in half.
        "reason": _clip_reason(proposal.get("reason") or ""),
        "decided_by": None if status == "pending" else "operator",
        "decided_ts": None,
        "kind": "improvement",
        "source": "improvement",
        "scope": scope,
        "origin": proposal.get("origin"),
        "draft": draft,
        "can_approve": bool(scope and status == "pending" and not blocked),
        "blocked_reason": blocked,
        # 2026-12-30: age in days since the proposal was written (0.0 when the
        # timestamp is unusable) — an undecided proposal must not be timeless.
        "age_days": age,
    }


def _improvement_records(status=None):
    """Pending (or decided) improvement proposals, newest first. Never raises."""
    try:
        from longrun.util import improve
        proposals = improve.list_proposals(status=status)
    except Exception:  # noqa: BLE001 — a missing proposal store is simply empty
        return []
    return [_improvement_view(p) for p in proposals if p.get("id")]


def _session_titles(sessions=None):
    """{session_id: title} for the live session store, or {} on any fault.

    Lets the inbox tie a TOOL-GATE approval to the session that asked for it. The
    chat loop records `run_id = session id` (agent.py `gated_call`), so a record
    whose run_id names a live session IS that session's; an `agent_run_v2` run
    (`run_xxx`) matches nothing and correctly stays session-less. The inbox is the
    ONE owner of this resolution — the WebUI, the CLI and `harness.status` just
    read the field, they never re-derive it.

    `sessions` lets a caller that has ALREADY scanned the store hand the rows in
    instead of paying a second scan (see `unified_bundle`).
    """
    try:
        if sessions is None:
            from longrun.memory import stores as _st
            sessions = _st.list_sessions() or []
        return {str(s.get("id")): (s.get("title") or "")
                for s in sessions if s.get("id")}
    except Exception:  # noqa: BLE001 — a broken store must not empty the inbox
        return {}


def unified_bundle(status=None, limit=100):
    """The inbox rows AND their stats from ONE scan of the session store.

    2026-12-08 (measured, 131 sessions): `/api/approvals` called `list_unified` and
    `stats_unified` back to back, and EACH walked every session twice
    (`_session_titles` + `docs.status` per session) — 610 ms per poll/switch. One
    scan answers both; the two public readers below keep their exact shapes.
    """
    try:
        from longrun.memory import stores as _st
        sessions = _st.list_sessions() or []
    except Exception:  # noqa: BLE001 — a broken store is simply an empty inbox
        sessions = []
    # COPIES: the inbox stamps age/expires_in on every row, and `list_all` hands
    # back the store's own dicts — stamping them in place wrote read-only
    # metadata into the record and froze the first computed age for ever
    # (evolve.review 2027-01-02).
    rows = [dict(r) for r in list_all(None, 100000)]
    _sess = _session_titles(sessions)
    _now = time.time()
    for rec in rows:
        rec.setdefault("kind", "tool")
        rec.setdefault("source", "tool")
        rec.setdefault("can_approve", rec.get("status") == "pending")
        rec.setdefault("blocked_reason", "")
        # autodebug 20270102-0545: an inbox row says HOW LONG it has waited, so
        # `pending_total` reads as 'waiting on the operator NOW' instead of a
        # card nobody can date (the live row had been pending 11 days).
        if rec.get("ts") is not None:
            try:
                rec["age_secs"] = max(0, int(_now - float(rec["ts"])))
                rec["age_days"] = round(rec["age_secs"] / 86400.0, 1)
            except (TypeError, ValueError):
                pass
        _dl = _pending_deadline(rec)
        if _dl is not None:
            # a legacy suspended row derives its deadline from `ts`, so the
            # inbox must show ITS urgency too, not only one with a stored
            # expires_at (evolve.review 2027-01-02).
            rec["expires_in_secs"] = max(0, int(_dl - _now))
        # 2026-11-21 (operator): "approvals open permission instead of the specific
        # session where approval is placed!". A decision belongs to the session
        # waiting on it — NAME it here so every consumer can show/jump to it.
        if not rec.get("session"):
            _rid = str(rec.get("run_id") or rec.get("turn_scope") or "")
            if _rid and _rid in _sess:
                rec["session"] = _rid
                rec["session_title"] = _sess[_rid]
    impro = _improvement_records(None)
    docs_rows = _document_records(None, sessions)
    rows.extend(impro)
    rows.extend(docs_rows)
    if status:
        rows = [r for r in rows if r.get("status") == status]
    rows.sort(key=lambda r: r.get("ts") or 0, reverse=True)
    st = stats()
    st["improvement_pending"] = sum(1 for r in impro if r.get("status") == "pending")
    st["documents_pending"] = sum(1 for r in docs_rows if r.get("status") == "pending")
    st["pending_total"] = (st.get("pending", 0) + st["improvement_pending"]
                           + st["documents_pending"])
    # the age of the OLDEST pending item, so a stale queue is visible at a glance
    _ages = [r.get("age_secs") for r in rows
             if r.get("status") == "pending" and r.get("age_secs") is not None]
    st["oldest_pending_age_secs"] = max(_ages) if _ages else None
    return rows[:limit], st


def list_unified(status=None, limit=100):
    """The operator's single approval inbox: tool gates + improvement proposals
    + plan/spec documents awaiting a decision. One scan — see `unified_bundle`."""
    return unified_bundle(status, limit)[0]


#: `sid -> (stamp, row-or-None)` for `_document_records`. The inbox asks "does this
#: session have a pending document?" for EVERY session, and `docs.status()` parses the
#: whole session JSON (messages included) — 132 parses per poll, measured 610 ms idle
#: and **2.3 s with four turns running** (2026-12-08: "running sessions make it heavy to
#: change session"). A session file's (mtime, size) plus the document file's mtime is a
#: content stamp: unchanged ⇒ the same row, so the scan parses only what moved.
_DOC_ROWS = {}
_DOC_ROWS_LOCK = threading.Lock()


def _doc_stamp(sid, doc_path=""):
    """`(sess_stamp, doc_mtime_ns)` or None when the session file is gone."""
    try:
        st = os.stat(os.path.join(paths.SESSIONS_DIR, str(sid) + ".json"))
    except OSError:
        return None
    try:
        dm = os.stat(str(doc_path)).st_mtime_ns if doc_path else 0
    except OSError:
        dm = 0
    return ((st.st_mtime_ns, st.st_size), dm)


def _document_records(status=None, sessions=None):
    """Plan/spec documents with an ACTIVE record, in the same inbox.

    Until 2026-11-16 the document decision lived ONLY in the bar above the
    composer: the right-hand Approvals panel listed tool gates and improvement
    proposals, so a generated plan/spec was invisible to the operator unless they
    happened to be on that session. Operator: *"the approval spec and plan shall
    appear in the RH panel approval"*. One row per session with a document; the
    panel's approve/deny map to `docs.approve`/`docs.reject` (deny = reject).
    Never raises: a broken session file is simply not a row.

    Rows are CACHED per session behind a content stamp (see `_doc_stamp`): a poll
    re-parses only the sessions whose file changed, so the cost follows the number of
    RUNNING turns instead of the number of stored sessions.
    """
    out = []
    if sessions is None:
        try:
            from longrun.memory import stores as _st
            sessions = _st.list_sessions() or []
        except Exception:  # noqa: BLE001 — the inbox must survive a broken store
            return out
    try:
        from longrun.plan import docs as _docs
    except Exception:  # noqa: BLE001
        return out
    live = set()
    for s in sessions:
        sid = str(s.get("id") or "")
        if not sid:
            continue
        live.add(sid)
        with _DOC_ROWS_LOCK:
            cached = _DOC_ROWS.get(sid)
        if cached is not None:
            row = cached[1]
            stamp = _doc_stamp(sid, (row or {}).get("path") or "")
            if stamp is not None and stamp == cached[0]:
                if row and (not status or row.get("status") == status):
                    out.append(row)
                continue
        row = _document_row(sid, s, _docs)
        with _DOC_ROWS_LOCK:
            _DOC_ROWS[sid] = (_doc_stamp(sid, (row or {}).get("path") or ""), row)
        if row and (not status or row.get("status") == status):
            out.append(row)
    with _DOC_ROWS_LOCK:
        for _k in [k for k in _DOC_ROWS if k not in live]:
            _DOC_ROWS.pop(_k, None)
    return out


def _document_row(sid, s, _docs):
    """One session's inbox row (or None). The ONLY place that reads `docs.status`."""
    try:
        st = _docs.status(sid) or {}
    except Exception:  # noqa: BLE001
        return None
    a = st.get("active") or {}
    if not a:
        return None
    kind = str(a.get("kind") or "plan")
    doc_status = str(a.get("status") or "proposed")
    # 2026-11-17 (operator): *"rejecting spec or plan into the approvals RH
    # panel doesn't make the approval entity to disappear"*. A rejected
    # document is NOT a decision waiting for anybody: it has no row here, not
    # even as `decided`. The record itself stays on the session (the model is
    # told "the operator REJECTED it" on the next turn), and the composer bar
    # closes with it — an inbox is a list of open questions.
    if doc_status == "rejected":
        return None
    implement = bool(a.get("implement"))
    # Two decisions: the content (proposed → approved/rejected) and the
    # implementation (approved → implement). Either one outstanding = pending.
    # MIGRATION (2026-11-17): an `approved` record written BEFORE the second
    # decision has no `decided_ts` — its gate was already released by the old
    # `approve`, so it is DECIDED, not an outstanding ▶ (otherwise every old
    # document reappears in the operator's inbox as a new task).
    legacy = doc_status == "approved" and not implement and not a.get("decided_ts")
    pending = (doc_status == "proposed") or (doc_status == "approved" and not implement
                                             and not legacy)
    state = "pending" if pending else "decided"
    ts = a.get("ts")
    if not ts:
        try:
            ts = os.path.getmtime(str(a.get("path") or ""))
        except OSError:
            ts = 0
    return {
        "id": "doc:" + sid,
        "ts": ts,
        "run_id": sid,
        "session": sid,
        "session_title": s.get("title") or "",
        "tool": "docs.%s" % kind,
        "args": {"session": sid},
        "summary": "%s document · %s · %s"
                   % (kind, a.get("title") or "(untitled)", a.get("rel_path") or a.get("path") or ""),
        "status": state,
        "doc_status": doc_status,
        "implement": implement,
        "can_implement": (doc_status == "approved" and not implement
                          and not legacy and not a.get("stale")),
        "path": a.get("path") or "",
        # The row names the decision that is ACTUALLY open: for a proposed
        # document it is the content, for an approved one it is ▶ (and reject
        # withdraws it). One sentence with the wrong verb reads as a bug.
        "reason": ("the plan/spec bar awaits your decision — approve the document, then ▶ to "
                   "authorise the implementation (the file stays on disk)"
                   if doc_status == "proposed" else
                   "already approved — ▶ authorises the implementation; reject withdraws "
                   "the document (the file stays on disk)"),
        "decided_by": None if pending else "operator",
        "decided_ts": a.get("decided_ts"),
        "kind": "document",
        "source": "document",
        "can_approve": doc_status == "proposed" and not a.get("stale"),
        "blocked_reason": ("the recorded file is missing on disk" if a.get("stale") else ""),
    }


def stats_unified():
    """Tool-gate stats plus the improvement backlog and pending documents.
    One scan — see `unified_bundle`."""
    return unified_bundle(None, 100000)[1]


def get_any(aid):
    """Look up a tool approval, an `imp:<proposal-id>` request or a `doc:<sid>`."""
    key = str(aid or "")
    if key.startswith("imp:"):
        try:
            from longrun.util import improve
            proposal = improve.get_proposal(key[4:])
            return _improvement_view(proposal) if proposal else None
        except Exception:  # noqa: BLE001
            return None
    if key.startswith("doc:"):
        return next((r for r in _document_records() if r["id"] == key), None)
    return get(key)


def decide_any(aid, decision, by="human"):
    """Decide any queue from one entry point. Returns {ok, approval|error}."""
    key = str(aid or "")
    if key.startswith("imp:"):
        try:
            from longrun.util import improve
            res = improve.decide(key[4:], "approve" if decision in ("approve", "accept") else decision)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "proposal decision failed: %s" % e}
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error") or "proposal decision failed"}
        return {"ok": True, "approval": _improvement_view(res)}
    if key.startswith("doc:"):
        # `deny` on a document is the same act as `reject` in the bar: the decision
        # is recorded and the write gate is released; the file stays on disk.
        sid = key[4:]
        try:
            from longrun.plan import docs as _docs
            if str(decision) in ("implement", "authorise", "authorize"):
                _docs.implement(sid)
            elif decision in ("approve", "accept"):
                _docs.approve(sid)
            else:
                _docs.reject(sid)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "document decision failed: %s" % e}
        rec = next((r for r in _document_records() if r["id"] == key), None)
        if not rec:
            # A rejected document leaves the inbox on purpose (it is not an open
            # question any more), so the caller still gets an honest answer instead
            # of an empty body: this id, this session, decided.
            rec = {"id": key, "session": sid, "kind": "document",
                   "source": "document", "status": "decided", "tool": "docs"}
        return {"ok": True, "approval": rec}
    rec = decide(key, decision, by)
    if not rec:
        return {"ok": False, "error": "approval not found"}
    rec.setdefault("kind", "tool")
    rec.setdefault("source", "tool")
    return {"ok": True, "approval": rec}


def decide(aid, decision, by="human"):
    """decision: approve | deny | expire. Returns the updated record or None."""
    status = {"approve": "approved", "deny": "denied", "expire": "expired"}.get(decision)
    if status is None:
        return None
    with _lock:
        rec = get(aid)
        if not rec:
            return None
        if rec["status"] != "pending":
            return rec
        # a decision on a card whose deadline already passed is a decision on an
        # EXPIRED record (`get` above normally flipped it already; this guards a
        # race between the read and the write). evolve.review 2027-01-02.
        if _expire_one(rec, time.time(), _pending_ttl_secs()):
            _persist()
            return rec
        rec["status"] = status
        rec["decided_by"] = by
        rec["decided_ts"] = round(time.time(), 3)
        if status != "approved":
            # A refusal is itself the observation that nothing was dispatched:
            # every door returns before `execute` unless the status is approved.
            rec["dispatched"] = False
            rec["effect"] = {"applied": False, "witness": ""}
        _persist()
    _events.setdefault(aid, threading.Event()).set()
    return rec


def record_outcome(aid, ok, witness="", dispatched=True):
    """Attach the dispatch/effect half of the audit chain to a decided record.

    Round 112 (arXiv:2611.19237): `create` records the generated call and
    `decide` the human decision; this is the ONE producer of the other two
    observables, called by the tool gate right after (or instead of) dispatch.
    `witness` is the tool's own evidence payload — empty means the effect has no
    native record, which the audit reports rather than hides. `ok=None` is an
    AMBIGUOUS outcome (a timeout/kill may have completed); it is recorded as
    `applied: None`, never coerced to False, because the audit must not report
    unknown work as lost work. Never raises: an audit bookkeeping write must not
    break a call.
    """
    try:
        with _lock:
            rec = get(aid)
            if not rec:
                return None
            rec["dispatched"] = bool(dispatched)
            rec["effect"] = {"applied": None if ok is None else bool(ok),
                             "witness": str(witness or "")[:500]}
            _persist()
        return rec
    except Exception:  # noqa: BLE001 — bookkeeping must never break the gate
        return None


def audit_records(limit=500):
    """The live gate's decided records in `harness.approval_audit`'s shape.

    One adapter, in the store that owns the schema: status -> decision,
    `summary` -> generated call, and the outcome the gate recorded. A record
    whose `dispatched` is still `None` predates the producer (or the process
    died before dispatch was observed), so it is left out instead of being
    reported as a failure.
    """
    rows = []
    for rec in list_all(None, limit):
        if rec.get("dispatched") is None:
            continue
        status = str(rec.get("status") or "")
        if status in ("approved", "auto_approved"):
            decision = "approve"
        elif status == "denied":
            decision = "reject"
        else:                     # expired: nobody decided
            decision = "undecided"
        effect = rec.get("effect") if isinstance(rec.get("effect"), dict) else {}
        applied = effect.get("applied")
        rows.append({
            "id": rec.get("id"),
            "decision": decision,
            "intent": rec.get("reason") or "",
            "generated_call": rec.get("summary") or "",
            "dispatched": bool(rec.get("dispatched")),
            # `None` = ambiguous outcome (timeout/kill), distinct from False.
            "effect": {"applied": None if applied is None else bool(applied),
                       "witness": effect.get("witness") or ""},
        })
    return rows


def delete(aid):
    """Remove one approval record and its wait event (JAG-318).

    Returns ``{ok, deleted, removed}``.
    """
    aid = str(aid or "").strip()
    if not aid:
        return {"ok": False, "error": "id required"}
    with _lock:
        store = _load()
        before = len(store["approvals"])
        store["approvals"] = [r for r in store["approvals"] if r.get("id") != aid]
        removed = before - len(store["approvals"])
        if removed:
            _persist()
        _events.pop(aid, None)   # JAG-318: do not leak a threading.Event per id
    return {"ok": True, "deleted": aid, "removed": removed}


def clear(status=None, keep_pending=True):
    """Delete decided approvals — every record, or only `status` (JAG-318).

    Pending approvals are KEPT by default: an unanswered human request must never
    be dropped silently. Returns ``{ok, removed}``.
    """
    with _lock:
        store = _load()

        def victim(r):
            if status:
                return r.get("status") == status
            return (r.get("status") != "pending") if keep_pending else True

        victims = [r for r in store["approvals"] if victim(r)]
        if victims:
            store["approvals"] = [r for r in store["approvals"] if not victim(r)]
            _persist()
        for r in victims:
            _events.pop(r.get("id"), None)
    return {"ok": True, "removed": len(victims)}


def wait(aid, timeout=None, checkpoint=None, poll=0.5):
    """Block until the approval is decided. `checkpoint()` is called every `poll`
    seconds so a run can still be paused/aborted while it waits."""
    timeout = float(timeout if timeout is not None else registry.load_config()["approvals"]["timeout_secs"])
    ev = _events.setdefault(aid, threading.Event())
    deadline = time.time() + timeout
    while True:
        if checkpoint:
            checkpoint()
        rec = get(aid)
        if rec and rec["status"] != "pending":
            return rec
        remaining = deadline - time.time()
        if remaining <= 0:
            return decide(aid, "expire", by="timeout") or get(aid)
        if ev.wait(min(poll, remaining)):
            ev.clear()

