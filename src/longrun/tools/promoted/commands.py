"""Promoted tool namespace: commands — user-defined `/` slash commands.

A command is a NAME + description + PROMPT the composer expands. The WebUI edits
them from Settings; no agent tool existed. Each action delegates to
`core/commands`, the ONE store (`data/commands.yaml`) the HTTP endpoints use, so
the built-in names and the collision rules are enforced in one place.
"""
_ACTION_DOC = "search | list | get | save | delete"

TOOL_SCHEMAS = {
    "commands.search": {
        "description": (
            "Find user `/` commands by `keys` — comma-separated patterns (`*`/`?` "
            "wildcards, case-insensitive), e.g. `keys=\"*deploy*,*fix*\"`. Matches on "
            "name/description/aliases; ANY key matches (OR). Returns only the matches "
            "(name, description, aliases, mode). The token-cheap lookup."
        ),
        "type": "object",
        "properties": {
            "keys": {"type": "string", "description": "patterns to match, comma-separated, e.g. '*deploy*,*fix*'"},
        },
        "required": [],
        "approval": "auto",
    },
    "commands.list": {
        "description": (
            "List EVERY user-defined `/` command (name, description, aliases, mode). "
            "DEPRECATED (token-heavy): prefer `commands.search` with `keys`."
        ),
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
    "commands.get": {
        "description": "Read one user command by `name`.",
        "type": "object",
        "properties": {"name": {"type": "string", "description": "command name"}},
        "required": ["name"],
        "approval": "auto",
    },
    "commands.save": {
        "description": (
            "Create or replace a user `/` command. `name` is the identity (lowercase "
            "[a-z0-9_-], max 32). `prompt` is required; `mode` is send|insert; a name "
            "matching a built-in command is refused."
        ),
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "command name"},
            "description": {"type": "string", "description": "one-line description"},
            "prompt": {"type": "string", "description": "the prompt the command expands to"},
            "aliases": {"type": "array", "items": {"type": "string"}, "description": "alternative tokens"},
            "mode": {"type": "string", "enum": ["send", "insert"], "default": "send",
                       "description": "send (default) dispatches the expanded prompt immediately; insert drops it into the composer for editing first"},
        },
        "required": ["name", "prompt"],
        "approval": "auto",
    },
    "commands.delete": {
        "description": "Delete one user command by `name`.",
        "type": "object",
        "properties": {"name": {"type": "string", "description": "command name"}},
        "required": ["name"],
        "approval": "auto",
    },
}


def execute(args, run_id=None, subtool=None):
    from longrun.core import commands as _cmds
    a = args or {}
    st = str(subtool or "search").strip().lower()

    if st in ("search", "list"):
        from longrun.tools.promoted._patterns import filter_rows
        res = _cmds.list_commands()
        rows = res.get("commands") or []
        if st == "search":
            rows = filter_rows(rows, a.get("keys") or a.get("query"),
                               fields=("name", "description", "aliases"))
        lines = ["%d command(s)%s in %s"
                 % (len(rows),
                    " matching %r" % a.get("keys") if st == "search" and a.get("keys") else "",
                    res.get("path") or "")]
        for c in rows[:80]:
            lines.append("  /%-20s %s" % (c.get("name"), (c.get("description") or "")[:70]))
        return {"ok": True, "stdout": "\n".join(lines), "count": len(rows), "commands": rows,
                "path": res.get("path"), "reserved": res.get("reserved") or []}

    if st == "get":
        name = str(a.get("name") or "").strip()
        row = _cmds.get(name)
        if row is None:
            return {"ok": False, "error": "unknown command %r" % name, "stdout": ""}
        return {"ok": True, "stdout": "/%s :: %s" % (row.get("name"), row.get("description") or ""),
                "command": row}

    if st == "save":
        res = _cmds.upsert(a)
        return {"ok": bool(res.get("ok")), "result": res,
                "stdout": "save /%s: %s" % (a.get("name"), "ok" if res.get("ok") else res.get("error"))}

    if st == "delete":
        name = str(a.get("name") or "").strip()
        res = _cmds.remove(name)
        return {"ok": bool(res.get("ok")), "result": res,
                "stdout": "delete /%s: %s" % (name, "ok" if res.get("ok") else res.get("error"))}

    return {"ok": False, "error": "unknown commands action %r (%s)" % (st, _ACTION_DOC),
            "stdout": ""}
