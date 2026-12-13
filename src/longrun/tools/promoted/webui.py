"""Promoted tool namespace: webui.reload — ask the WebUI page to reload itself.

A browser tab only reloads itself; the server cannot reach into it. So this tool
PUBLISHES `webui.reload` on the live feed (`core/server.publish`) and every open
WebUI page reloads on that event (the listener lives in
`webui/assets/app/15-feed.js`). It is the agent-facing twin of the brand menu's
"reload interface" — without it the agent had NO way to refresh the operator's
page (measured 2026-12-13: `self.tools {query:"browser reload page ..."}` found
nothing, so the model concluded the capability did not exist).

Not session-scoped: reloading all connected pages is the point (a new build or a
new tool must be picked up everywhere). Harmless and idempotent from the model's
side — it changes nothing server-side.
"""
_ACTION_DOC = "run"

TOOL_SCHEMAS = {
    "webui.reload": {
        "description": (
            "Reload the operator's WebUI page (browser tab) so it picks up a new "
            "build or newly registered tools. Publishes `webui.reload` on the live "
            "feed; every open page refreshes. Use it after a merge/restart or a tool "
            "change, instead of asking the operator to press F5. `note` is a short "
            "reason shown to the operator. No arguments are required."
        ),
        "type": "object",
        "properties": {
            "note": {"type": "string", "description": "short reason for the reload"},
        },
        "required": [],
        "approval": "auto",
    },
}


def execute(args, run_id=None, subtool=None):
    a = args or {}
    st = str(subtool or "run").strip().lower()
    if st not in ("run", "reload"):
        return {"ok": False, "error": "unknown webui action %r (%s)" % (st, _ACTION_DOC),
                "stdout": ""}
    note = str(a.get("note") or "").strip()
    try:
        from longrun.core import server as _server
        _server.publish("webui.reload", note=note, by=run_id or "")
    except Exception as e:  # noqa: BLE001 — the publish must not crash the turn
        return {"ok": False, "error": "could not publish webui.reload: %s" % e, "stdout": ""}
    return {"ok": True, "reloaded": True, "note": note,
            "stdout": ("asked every open WebUI page to reload"
                       + (" (%s)" % note if note else ""))}
