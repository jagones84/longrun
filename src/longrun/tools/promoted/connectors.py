"""Promoted tool namespace: connectors — the Settings ▸ Connectors surface.

The WebUI can list, install and TEST connectors (market items of kind
`connector`); no agent tool existed, so the same act was WebUI-only. Each action
delegates to `core/connectors`, the ONE implementation the HTTP endpoints use.
"""
_ACTION_DOC = "search | list | install | test"

TOOL_SCHEMAS = {
    "connectors.search": {
        "description": (
            "Find connectors by `keys` — a comma-separated list of patterns (`*` "
            "and `?` are wildcards, case-insensitive), e.g. `keys=\"*git*,*slack*\"`. "
            "Matches on name/title/category/id; ANY key matches (OR). Returns only "
            "the matches with key state (set/missing) and client state "
            "(installed/enabled). Names only — key VALUES never leave the .env. "
            "This is the token-cheap way to look up connectors."
        ),
        "type": "object",
        "properties": {
            "keys": {
                "type": "string",
                "description": "patterns to match, comma-separated, `*`/`?` wildcards, e.g. '*git*,*time*'",
            },
        },
        "required": [],
        "approval": "auto",
    },
    "connectors.list": {
        "description": (
            "List EVERY connector in the catalog with its key state (set/missing) "
            "and client state (installed/enabled). Names only — key VALUES never "
            "leave the gitignored .env. "
            "DEPRECATED (token-heavy): prefer `connectors.search` with `keys`, which "
            "filters server-side and returns only the matches."
        ),
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
    "connectors.install": {
        "description": (
            "Install a connector's server by catalog `id`, then report the keys "
            "still missing. Installing does NOT enable it."
        ),
        "type": "object",
        "properties": {"id": {"type": "string", "description": "connector catalog item id"}},
        "required": ["id"],
        "approval": "auto",
    },
    "connectors.test": {
        "description": (
            "Validate an installed connector by `id` WITHOUT enabling or persisting "
            "anything; reports the exact missing key when a credential is absent."
        ),
        "type": "object",
        "properties": {"id": {"type": "string", "description": "connector catalog item id"}},
        "required": ["id"],
        "approval": "auto",
    },
}


def execute(args, run_id=None, subtool=None):
    from longrun.core import connectors as _conn
    from longrun.tools.promoted._patterns import filter_rows
    a = args or {}
    st = str(subtool or "search").strip().lower()

    if st in ("search", "list"):
        res = _conn.available()
        rows = res.get("connectors") or []
        if st == "search":
            rows = filter_rows(rows, a.get("keys") or a.get("query"))
        total = len(rows)
        lines = ["%d connector(s)%s" % (total, " matching %r" % a.get("keys") if st == "search" and a.get("keys") else "")]
        for c in rows[:60]:
            state = "installed" if c.get("installed") else "—"
            if c.get("enabled"):
                state = "enabled"
            miss = ",".join(c.get("missing") or [])
            lines.append("  %-24s %-9s %s%s"
                         % (c.get("name"), state, (c.get("title") or "")[:60],
                            ("  missing:" + miss) if miss else ""))
        if total > 60:
            lines.append("  … %d more (narrow `keys`)" % (total - 60))
        # Bounded payload: 200 full rows (keys/publisher/…) offloaded mid-turn.
        compact = [{"id": c.get("id"), "name": c.get("name"),
                    "title": (c.get("title") or "")[:120], "category": c.get("category"),
                    "installed": bool(c.get("installed")), "enabled": bool(c.get("enabled")),
                    "missing": c.get("missing") or []} for c in rows[:60]]
        return {"ok": True, "stdout": "\n".join(lines), "count": total,
                "connectors": compact,
                "errors": res.get("errors") or [], "note": res.get("note")}

    if st == "install":
        iid = str(a.get("id") or "").strip()
        if not iid:
            return {"ok": False, "error": "id required", "stdout": ""}
        res = _conn.install(iid)
        return {"ok": bool(res.get("ok")), "result": res,
                "stdout": "install %s: %s" % (iid, "ok" if res.get("ok") else res.get("error"))}

    if st == "test":
        iid = str(a.get("id") or "").strip()
        if not iid:
            return {"ok": False, "error": "id required", "stdout": ""}
        res = _conn.test(iid)
        return {"ok": bool(res.get("ok")), "result": res,
                "stdout": "test %s: %s" % (iid, "ok" if res.get("ok") else res.get("error"))}

    return {"ok": False, "error": "unknown connectors action %r (%s)" % (st, _ACTION_DOC),
            "stdout": ""}
