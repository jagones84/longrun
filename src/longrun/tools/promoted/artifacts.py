"""Promoted tool namespace: artifacts — the MyArtifacts surface.

The toolbar's Artifacts tab lists the files the harness produced (journal index,
a workspace tree, or the union of every session workspace). No agent tool existed.
`artifacts.list` delegates to the SAME `artifacts_list` the HTTP endpoint calls, so
the scopes, the sandboxed roots and the limit cap are enforced in ONE place.
"""
_ACTION_DOC = "list"

TOOL_SCHEMAS = {
    "artifacts.list": {
        "description": (
            "List files the harness produced. `scope`: journal (default, cross-session "
            "index of what was written), workspace (artifact files under `workspace` on "
            "disk), or sessions (union of every session's workspace folder). Filters: "
            "`session`, `kind`, `query`, `limit`; `workspace` is required for scope=workspace."
        ),
        "type": "object",
        "properties": {
            "scope": {"type": "string", "enum": ["journal", "workspace", "sessions"],
                      "default": "journal"},
            "session": {"type": "string", "description": "restrict to one session id"},
            "kind": {"type": "string", "description": "artifact kind filter"},
            "query": {"type": "string", "description": "text match on the path"},
            "limit": {"type": "integer", "description": "max rows"},
            "workspace": {"type": "string", "description": "workspace path (required for scope=workspace)"},
        },
        "required": [],
        "approval": "auto",
    },
}


def execute(args, run_id=None, subtool=None):
    from longrun.core.api_v02 import artifacts_list
    a = args or {}
    st = str(subtool or "list").strip().lower()
    if st != "list":
        return {"ok": False, "error": "unknown artifacts action %r (%s)" % (st, _ACTION_DOC),
                "stdout": ""}
    qs = {"scope": a.get("scope") or "journal"}
    for k_src, k_dst in (("session", "session"), ("kind", "kind"), ("query", "q"),
                         ("limit", "limit"), ("workspace", "workspace")):
        if a.get(k_src) not in (None, ""):
            qs[k_dst] = a.get(k_src)
    # 2026-12-13 (live, session a338e70cc38e): do NOT default `session` to the
    # CALLING session. `scope=journal` is the CROSS-session index, and naming the
    # caller narrowed it to its own (empty) workspace — the agent read "0
    # artifacts" while 312 existed. Only a session the caller NAMED narrows it.
    res = artifacts_list(qs)
    rows = res.get("artifacts") or res.get("items") or res.get("files") or []
    total = int(res.get("count") or len(rows))
    lines = ["%d artifact(s) (scope=%s%s)"
             % (total, qs["scope"], ", session=%s" % qs["session"] if qs.get("session") else "")]
    for it in rows[:60]:
        lines.append("  %s" % (it.get("path") or it.get("name") or it))
    if total > len(rows[:60]):
        lines.append("  … %d more (raise `limit` or name a `session`/`kind`)" % (total - len(rows[:60])))
    if res.get("error"):
        return {"ok": False, "error": res["error"], "stdout": "\n".join(lines)}
    # Bounded payload: the backend row set (312 live) carried full metadata and was
    # offloaded to a file. Return the count/kinds plus the rows we actually PRINT.
    return {"ok": True, "stdout": "\n".join(lines), "count": total,
            "kinds": res.get("kinds") or {},
            "artifacts": [{"path": it.get("path"), "kind": it.get("kind"),
                           "session": it.get("session")} for it in rows[:60]]}
