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
    if not qs.get("session"):
        qs["session"] = run_id or ""
    res = artifacts_list(qs)
    rows = res.get("items") or res.get("files") or res.get("artifacts") or []
    lines = ["%d artifact(s) (scope=%s)" % (len(rows), qs["scope"])]
    for it in rows[:60]:
        lines.append("  %s" % (it.get("path") or it.get("name") or it))
    if res.get("error"):
        return {"ok": False, "error": res["error"], "stdout": "\n".join(lines)}
    return {"ok": True, "stdout": "\n".join(lines), "result": res}
