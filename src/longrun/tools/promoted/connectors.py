"""Promoted tool namespace: connectors — the Settings ▸ Connectors surface.

The WebUI can list, install and TEST connectors (market items of kind
`connector`); no agent tool existed, so the same act was WebUI-only. Each action
delegates to `core/connectors`, the ONE implementation the HTTP endpoints use.
"""
_ACTION_DOC = "list | install | test"

TOOL_SCHEMAS = {
    "connectors.list": {
        "description": (
            "List every connector in the catalog with its key state (set/missing) "
            "and client state (installed/enabled). Names only — key VALUES never "
            "leave the gitignored .env."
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
    a = args or {}
    st = str(subtool or "list").strip().lower()

    if st == "list":
        res = _conn.available()
        rows = res.get("connectors") or []
        lines = ["%d connector(s)" % len(rows)]
        for c in rows[:60]:
            state = "installed" if c.get("installed") else "—"
            if c.get("enabled"):
                state = "enabled"
            miss = ",".join(c.get("missing") or [])
            lines.append("  %-24s %-9s %s%s"
                         % (c.get("name"), state, (c.get("title") or "")[:60],
                            ("  missing:" + miss) if miss else ""))
        if len(rows) > 60:
            lines.append("  … %d more (filter by name)" % (len(rows) - 60))
        # Bounded payload: 200 full rows (keys/publisher/…) offloaded mid-turn.
        compact = [{"id": c.get("id"), "name": c.get("name"),
                    "title": (c.get("title") or "")[:120], "category": c.get("category"),
                    "installed": bool(c.get("installed")), "enabled": bool(c.get("enabled")),
                    "missing": c.get("missing") or []} for c in rows[:60]]
        return {"ok": True, "stdout": "\n".join(lines), "count": len(rows),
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
