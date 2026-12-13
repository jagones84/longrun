"""Promoted tool namespace: webhooks — the Settings ▸ Webhooks surface.

A webhook lets an external event start a bound task on an agent (`mode=run`), be
observed (`observe`) or be triaged (`triage`). The WebUI drives it fully; no agent
tool existed. Each action delegates to `core/webhooks`, the ONE store and the ONE
implementation the HTTP endpoints use.
"""
_ACTION_DOC = "search | list | get | save | delete | deliveries"

# Fields `core/webhooks.save_hook` reads; the tool passes them through unchanged
# so the WebUI form and the agent call create the SAME object.
_BODY_FIELDS = ("id", "agent", "aim", "goal", "mode", "enabled",
                "event_field", "match_any", "rotate")


def _hook_line(h):
    return "  %-20s %-8s %-8s agent=%s  %s" % (
        h.get("id"), h.get("mode"),
        "on" if h.get("enabled") else "off",
        h.get("agent") or "—", (h.get("aim") or h.get("goal") or "")[:60])


TOOL_SCHEMAS = {
    "webhooks.search": {
        "description": (
            "Find webhooks by `keys` — comma-separated patterns (`*`/`?` wildcards, "
            "case-insensitive), e.g. `keys=\"*deploy*,*ci*\"`. Matches on "
            "id/agent/aim; ANY key matches (OR). Returns only the matches with mode, "
            "enabled, target agent and brief (no secret). The token-cheap lookup."
        ),
        "type": "object",
        "properties": {
            "keys": {"type": "string", "description": "patterns to match, comma-separated, e.g. '*deploy*,*ci*'"},
        },
        "required": [],
        "approval": "auto",
    },
    "webhooks.list": {
        "description": (
            "List EVERY webhook with its mode, enabled flag, target agent and brief "
            "(no secret). "
            "DEPRECATED (token-heavy): prefer `webhooks.search` with `keys`."
        ),
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
    "webhooks.get": {
        "description": "Read one webhook by `id` (no secret).",
        "type": "object",
        "properties": {"id": {"type": "string", "description": "webhook id"}},
        "required": ["id"],
        "approval": "auto",
    },
    "webhooks.save": {
        "description": (
            "Create or update a webhook. `id` (lowercase [a-z0-9_-]) is the identity. "
            "`agent` is an org agent (A12) or a session id. `mode` is run|observe|triage "
            "(run/observe need `aim`; triage needs the agent). `event_field` is a dotted "
            "path or header:<Name>. `match_any` is a list of substrings. `rotate=true` "
            "re-issues the secret (returned ONLY on create/rotate)."
        ),
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "webhook id [a-z0-9][a-z0-9_-]{0,63}"},
            "agent": {"type": "string", "description": "target org agent (A12) or session id"},
            "aim": {"type": "string", "description": "the delegation brief for mode=run/observe"},
            "mode": {"type": "string", "enum": ["run", "observe", "triage"], "default": "run",
                     "description": "run (default) dispatches one job with the pre-bound aim; observe only records would_run and dispatches nothing; triage starts one plan-only advisory turn (aim optional, agent required)"},
            "enabled": {"type": "boolean", "default": True,
                        "description": "false pauses the inlet without deleting it (default true)"},
            "event_field": {"type": "string", "default": "event", "description": "dotted path or header:<Name>"},
            "match_any": {"type": "array", "items": {"type": "string"}, "description": "substrings that must match"},
            "rotate": {"type": "boolean", "default": False, "description": "re-issue the secret"},
        },
        "required": ["id"],
        "approval": "auto",
    },
    "webhooks.delete": {
        "description": "Delete one webhook by `id`.",
        "type": "object",
        "properties": {"id": {"type": "string", "description": "webhook id"}},
        "required": ["id"],
        "approval": "auto",
    },
    "webhooks.deliveries": {
        "description": "Recent deliveries of one webhook by `id` (`limit` caps the rows).",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "webhook id"},
            "limit": {"type": "integer", "default": 20, "description": "max delivery rows"},
        },
        "required": ["id"],
        "approval": "auto",
    },
}


def execute(args, run_id=None, subtool=None):
    from longrun.core import webhooks as _wh
    a = args or {}
    st = str(subtool or "search").strip().lower()

    if st in ("search", "list"):
        from longrun.tools.promoted._patterns import filter_rows
        res = _wh.list_hooks()
        hooks = res.get("hooks") or []
        if st == "search":
            hooks = filter_rows(hooks, a.get("keys") or a.get("query"),
                                fields=("id", "agent", "aim", "goal", "mode"))
        lines = ["%d webhook(s)%s"
                 % (len(hooks), " matching %r" % a.get("keys") if st == "search" and a.get("keys") else "")]
        lines += [_hook_line(h) for h in hooks[:60]]
        return {"ok": True, "stdout": "\n".join(lines), "count": len(hooks), "hooks": hooks[:60]}

    if st == "get":
        hid = str(a.get("id") or "").strip()
        h = _wh.get_hook(hid)
        if h is None:
            return {"ok": False, "error": "unknown webhook %r" % hid, "stdout": ""}
        return {"ok": True, "stdout": _hook_line(h), "hook": h}

    if st == "save":
        body = {k: a.get(k) for k in _BODY_FIELDS if k in a}
        res = _wh.save_hook(body)
        return {"ok": bool(res.get("ok")), "result": res,
                "stdout": "save %s: %s" % (a.get("id"), "ok" if res.get("ok") else res.get("error"))}

    if st == "delete":
        hid = str(a.get("id") or "").strip()
        res = _wh.delete_hook(hid)
        return {"ok": bool(res.get("ok")), "result": res,
                "stdout": "delete %s: %s" % (hid, "ok" if res.get("ok") else res.get("error"))}

    if st == "deliveries":
        hid = str(a.get("id") or "").strip()
        res = _wh.deliveries(hid, limit=int(a.get("limit") or 20))
        return {"ok": bool(res.get("ok")), "result": res,
                "stdout": "deliveries %s: %s" % (hid, res.get("count", res.get("error")))}

    return {"ok": False, "error": "unknown webhooks action %r (%s)" % (st, _ACTION_DOC),
            "stdout": ""}
