"""Round 197: a memory write is a PROMOTION, not a save.

The 2027 field states the rule as a write-side gate, not a storage choice: a
durable agent fact carries a memory class, a purpose, the source units it came
from, its originating principal, a corroboration signal, a scope, a validity
window, a `supersedes` chain and a retraction owner — and the harness refuses a
proposal corroborated only by its own proposer, refuses the classes that carry
authority from an untrusted proposer, and never lets an UNCORROBORATED chat
remark become a durable fact ("the write policy saves it to the session, not the
profile") — an independent witness is what promotes a chat remark into profile.

Longrun today keeps the *storage* side: `memory/memory.py` carries `origin`,
`expires_ts` and `superseded_by`; `memory/operator_memory.py` guards the
operator write path; `harness/checks/memory_commune.py` proposes writes for
approval. Nothing anywhere in `src/longrun/` mentions *corroboration*, and no
proposal record exists. This module is that gate. It is PURE: dicts in, verdict
out — no clock (caller passes `now`), no store, no network, no app imports.

FORMAT: longrun-memory-promotion/1
"""

FORMAT = "longrun-memory-promotion/1"

# The classes a proposal may carry. A durable fact, a preference, a procedure, a
# relationship, an episode and a constraint may be promoted; the two classes
# that carry AUTHORITY may not be written by an untrusted proposer at all.
CLASSES = ("fact", "preference", "procedure", "relationship", "episode", "constraint")
AUTHORITY_CLASSES = ("authorization", "policy")
# `episode` is a CLASSES member but deliberately NOT durable: an episode is an
# event record kept as history, not a claim about the world, so it carries no
# validity window. Every class that ASSERTS something durable needs one.
DURABLE_CLASSES = ("fact", "preference", "procedure", "relationship", "constraint")
REQUIRED = ("memory_class", "purpose", "source_units", "originating_principal",
            "scope", "owner", "retraction", "corroboration")


def _txt(value):
    return str(value or "").strip()


def _refuse(code, detail):
    return {"format": FORMAT, "admit": False, "code": code, "detail": detail}


def _present(proposal, field):
    """A declared field: text is non-blank, a list or object is present even if empty."""
    if field not in (proposal or {}):
        return False
    value = (proposal or {}).get(field)
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _principal_name(principal):
    """The principal's NAME: a shaped principal names it, a bare label is itself."""
    if isinstance(principal, dict):
        return _txt(principal.get("principal") or principal.get("id")
                    or principal.get("name"))
    return _txt(principal)


def corroborate(proposal, witnesses):
    """Is the corroboration INDEPENDENT of the proposer? A proposer is not a witness.

    A witness counts only when it comes from NEITHER the proposal's own source
    sessions NOR its originating principal: a proposer restating itself in
    another session is still self-corroboration. ``witnesses`` is a list of
    ``{"kind", "principal", "session", "unit"}``; ``kind`` is what the source
    calls the corroboration signal (``customer_confirmed``, ``second_session``,
    ``human``).
    """
    own_sessions = set()
    for unit in (proposal or {}).get("source_units") or []:
        token = _txt(unit if isinstance(unit, str) else (unit or {}).get("session"))
        if token:
            own_sessions.add(token)
    proposer = _principal_name((proposal or {}).get("originating_principal"))
    principal_ok, independent = [], []
    for witness in witnesses or []:
        session = _txt((witness or {}).get("session"))
        # Resolve the witness principal the SAME way as the proposer's: a shaped
        # principal names it. A bare `_txt()` here would stringify a dict witness
        # principal, so a witness reusing the proposer's own shaped principal
        # would look different and count as independent (2027-01-01 review).
        principal = _principal_name((witness or {}).get("principal"))
        if not session and not principal:
            continue
        if session and session in own_sessions:
            continue                                  # the proposer's own session
        if principal and proposer and principal == proposer:
            continue                                  # the proposer restating itself
        if principal and principal != proposer:
            principal_ok.append(principal)
        independent.append(session or principal)
    return {"independent": bool(independent), "count": len(independent),
            "independent_sessions": sorted(independent),
            "independent_principals": sorted(principal_ok),
            "self_corroborated": not independent}


def validate(proposal, witnesses=None, now=None):
    """Admit or refuse ONE proposal. Refusal names the missing condition."""
    proposal = proposal or {}
    missing = [field for field in REQUIRED if not _present(proposal, field)]
    if missing:
        return _refuse("incomplete", "the proposal omits: %s" % ", ".join(missing))

    memory_class = _txt(proposal.get("memory_class")).lower()
    if memory_class not in CLASSES and memory_class not in AUTHORITY_CLASSES:
        return _refuse("unknown_class", "%r is not a memory class" % memory_class)

    if not (proposal.get("source_units") or []):
        return _refuse("no_evidence",
                       "source_units is empty: a durable fact must name where it "
                       "came from")

    principal = proposal.get("originating_principal") or {}
    if not isinstance(principal, dict):
        return _refuse("unshaped_principal",
                       "originating_principal must name the principal and whether "
                       "it is authenticated, not just a label")
    authenticated = bool(principal.get("authenticated"))

    if memory_class in AUTHORITY_CLASSES:
        if not authenticated:
            return _refuse("untrusted_authority",
                           "class %r carries authority and cannot be written by an "
                           "unauthenticated proposer" % memory_class)
        if not _principal_name(principal):
            return _refuse("unnamed_authority",
                           "class %r carries authority and must NAME the "
                           "authenticated principal that grounds it" % memory_class)
        return {"format": FORMAT, "admit": True, "code": "authority",
                "memory_class": memory_class, "detail":
                "authority class admitted on an authenticated principal"}

    witnesses = list(witnesses or [])
    if not witnesses:
        witnesses = list(proposal.get("corroboration") or [])
    support = corroborate(proposal, witnesses)
    if not support["independent"]:
        return _refuse("self_corroboration",
                       "every corroboration source is the proposer's own session: a "
                       "proposal never corroborates itself")

    scope = _txt(proposal.get("scope")).lower()
    if scope in ("", "global", "tenant", "unscoped"):
        session_units = [u for u in proposal.get("source_units") or []
                         if _txt(u if isinstance(u, str) else (u or {}).get("kind")) == "turn"]
        if session_units:
            return _refuse("scope_inflation",
                           "source is a chat turn but the scope is %r: the write policy "
                           "saves it to the session, not the profile" % scope)
        return _refuse("unscoped_write",
                       "a durable write must name its scope")

    if memory_class in DURABLE_CLASSES and not _txt(proposal.get("expires")):
        return _refuse("no_validity_window",
                       "class %r is durable and needs a validity window (expires)"
                       % memory_class)
    # The validity window is compared as ISO-8601 text (the caller's contract):
    # a zero-padded `YYYY-MM-DD`/`YYYY-MM-DDTHH:MM:SS` string sorts chronologically.
    expires = _txt(proposal.get("expires"))
    if now and expires and expires < _txt(now):
        return _refuse("already_expired",
                       "expires %r is before now %r" % (expires, now))

    may_authorize = list(proposal.get("may_authorize") or [])
    if may_authorize:
        return _refuse("unearned_authority",
                       "class %r may not declare may_authorize: only an authority "
                       "class carries the right to authorize" % memory_class)

    return {"format": FORMAT, "admit": True, "code": "admit",
            "memory_class": memory_class, "scope": scope,
            "corroboration": support,
            "may_inform": list(proposal.get("may_inform") or []),
            "may_authorize": may_authorize,
            "detail": "corroborated by %d independent source(s)" % support["count"]}


def promote(proposal, store, witnesses=None, now=None):
    """The write itself: insert, supersede an existing record, or refuse."""
    verdict = validate(proposal, witnesses=witnesses, now=now)
    if not verdict["admit"]:
        return {"format": FORMAT, "action": "refuse", "code": verdict["code"],
                "detail": verdict["detail"]}
    entries = (store or {}).get("entries") or []
    key = _txt((proposal or {}).get("key"))
    scope = _txt((proposal or {}).get("scope")).lower()
    supersedes = _txt((proposal or {}).get("supersedes"))
    if supersedes:
        target = [e for e in entries
                  if _txt((e or {}).get("id")) == supersedes
                  and _txt((e or {}).get("scope")).lower() == scope]
        if not target:
            return {"format": FORMAT, "action": "refuse", "code": "dangling_supersedes",
                    "detail": "supersedes %r names no record in scope %r" % (supersedes, scope)}
        return {"format": FORMAT, "action": "supersede", "code": "supersede",
                "target": supersedes, "detail": "replaces %r; the old record keeps its "
                                                "history and gains superseded_by" % supersedes}
    if key:
        same = [e for e in entries
                if _txt((e or {}).get("key")) == key
                and _txt((e or {}).get("scope")).lower() == scope]
        if same:
            return {"format": FORMAT, "action": "noop", "code": "already_held",
                    "target": _txt(same[0].get("id")),
                    "detail": "a record with this key already exists in this scope; "
                              "reuse it or supersede it explicitly to change it"}
    return {"format": FORMAT, "action": "insert", "code": "insert",
            "detail": "admitted with no existing record in the same scope"}


def advise(profile):
    """A batch of proposals: what the gate refused and why."""
    profile = profile or {}
    proposals = profile.get("proposals") or []
    now = _txt(profile.get("now")) or None
    witnesses = profile.get("witnesses") or []
    store = profile.get("store") or {}
    outcomes, codes = [], {}
    for proposal in proposals:
        if isinstance(proposal, dict) and "witnesses" in proposal:
            verdict = promote(proposal, store, proposal.get("witnesses"), now)
        else:
            verdict = promote(proposal, store, witnesses, now)
        outcomes.append({"proposal": _txt((proposal or {}).get("key"))
                         or _txt((proposal or {}).get("purpose")),
                         "action": verdict["action"], "code": verdict["code"]})
        codes[verdict["code"]] = codes.get(verdict["code"], 0) + 1
    admitted = len([o for o in outcomes if o["action"] != "refuse"])
    return {"format": FORMAT, "proposals": len(outcomes), "admitted": admitted,
            "refused": len(outcomes) - admitted, "codes": codes, "outcomes": outcomes,
            "write_policy": ("corroboration independent of the proposer; authority "
                             "classes only on an authenticated principal; a chat turn "
                             "stays in the session")}
