"""Promoted tool namespace: artifacts — the MyArtifacts surface.

The toolbar's Artifacts tab lists the files the harness produced (journal index,
a workspace tree, or the union of every session workspace). No agent tool existed.
`artifacts.list` delegates to the SAME `artifacts_list` the HTTP endpoint calls, so
the scopes, the sandboxed roots and the limit cap are enforced in ONE place.
"""
_ACTION_DOC = "search | list"

TOOL_SCHEMAS = {
    "artifacts.search": {
        "description": (
            "Find produced files by `keys` — comma-separated patterns (`*`/`?` "
            "wildcards, case-insensitive), e.g. `keys=\"*report*,*.md\"`. Matches on "
            "the artifact path; ANY key matches (OR). Same `scope`/`session`/`kind`/"
            "`limit` filters as the list form. Returns only the matches — the "
            "token-cheap way to find an artifact."
        ),
        "type": "object",
        "properties": {
            "keys": {"type": "string", "description": "patterns to match a path, comma-separated, e.g. '*report*,*.md'"},
            "scope": {"type": "string", "enum": ["journal", "workspace", "sessions"],
                      "default": "journal",
                      "description": "which corpus: journal (default, cross-session index of what was written) | workspace (files under `workspace` on disk) | sessions (union of every session's workspace)"},
            "session": {"type": "string", "description": "restrict to one session id"},
            "kind": {"type": "string", "description": "artifact kind filter"},
            "limit": {"type": "integer", "description": "max rows"},
            "workspace": {"type": "string", "description": "workspace path (required for scope=workspace)"},
        },
        "required": [],
        "approval": "auto",
    },
    "artifacts.list": {
        "description": (
            "List files the harness produced. `scope`: journal (default, cross-session "
            "index of what was written), workspace (artifact files under `workspace` on "
            "disk), or sessions (union of every session's workspace folder). Filters: "
            "`session`, `kind`, `query`, `limit`; `workspace` is required for scope=workspace. "
            "DEPRECATED (token-heavy): prefer `artifacts.search` with `keys`."
        ),
        "type": "object",
        "properties": {
            "scope": {"type": "string", "enum": ["journal", "workspace", "sessions"],
                      "default": "journal",
                      "description": "which corpus: journal (default, cross-session index of what was written) | workspace (files under `workspace` on disk) | sessions (union of every session's workspace)"},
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


def _key_ok(path, kind, keys):
    """Match `keys` against a path (and its kind) — the printed row is tiny, so
    filtering happens here on the backend rows."""
    from longrun.tools.promoted._patterns import row_matches
    return row_matches({"description": path, "kind": kind}, keys,
                       fields=("description", "kind"))


def execute(args, run_id=None, subtool=None):
    from longrun.core.api_v02 import artifacts_list
    a = args or {}
    st = str(subtool or "search").strip().lower()
    if st not in ("search", "list"):
        return {"ok": False, "error": "unknown artifacts action %r (%s)" % (st, _ACTION_DOC),
                "stdout": ""}
    qs = {"scope": a.get("scope") or "journal"}
    for k_src, k_dst in (("session", "session"), ("kind", "kind"), ("query", "q"),
                         ("limit", "limit"), ("workspace", "workspace")):
        if a.get(k_src) not in (None, ""):
            qs[k_dst] = a.get(k_src)
    want = int(a.get("limit") or 60)
    if st == "search":
        # Filtering happens HERE, so the caller's `limit` must bound the MATCHES,
        # not the FETCH: asking the backend for only `limit` rows hid every match
        # beyond the first page (measured live: `*.md` returned 0 with limit=3).
        qs["limit"] = 100000   # the config cap bounds this
    # 2026-12-13 (live, session a338e70cc38e): do NOT default `session` to the
    # CALLING session. `scope=journal` is the CROSS-session index, and naming the
    # caller narrowed it to its own (empty) workspace — the agent read "0
    # artifacts" while 312 existed. Only a session the caller NAMED narrows it.
    res = artifacts_list(qs)
    rows = res.get("artifacts") or res.get("items") or res.get("files") or []
    keys = a.get("keys") or a.get("query") if st == "search" else None
    if keys:
        rows = [r for r in rows if _key_ok(r.get("path") or r.get("name") or "", r.get("kind"), keys)]
    total = len(rows) if keys else int(res.get("count") or len(rows))
    page = rows[:min(want, 40)]
    lines = ["%d artifact(s)%s (scope=%s%s)"
             % (total, " matching %r" % a.get("keys") if keys else "", qs["scope"],
                ", session=%s" % qs["session"] if qs.get("session") else "")]
    for it in page:
        lines.append("  %s" % (it.get("path") or it.get("name") or it))
    if total > len(page):
        lines.append("  … %d more (narrow `keys`, or raise `limit`)" % (total - len(page)))
    if res.get("error"):
        return {"ok": False, "error": res["error"], "stdout": "\n".join(lines)}
    # No second copy of the rows: the stdout above already lists them, and a
    # duplicated `artifacts` array pushed a 102-match search past the offload limit
    # (live 2026-12-13). The count + kinds are the machine-readable summary.
    return {"ok": True, "stdout": "\n".join(lines), "count": total,
            "kinds": res.get("kinds") or {}}
