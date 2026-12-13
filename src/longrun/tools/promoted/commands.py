"""Promoted tool namespace: commands — user-defined `/` slash commands.

A command is a NAME + description + PROMPT the composer expands. The WebUI edits
them from Settings; no agent tool existed. Each action delegates to
`core/commands`, the ONE store (`data/commands.yaml`) the HTTP endpoints use, so
the built-in names and the collision rules are enforced in one place.
"""
_ACTION_DOC = "list | get | save | delete"

TOOL_SCHEMAS = {
    "commands.list": {
        "description": "List every user-defined `/` command (name, description, aliases, mode).",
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
            "mode": {"type": "string", "enum": ["send", "insert"], "default": "send"},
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
    st = str(subtool or "list").strip().lower()

    if st == "list":
        res = _cmds.list_commands()
        rows = res.get("commands") or []
        lines = ["%d command(s) in %s" % (len(rows), res.get("path") or "")]
        for c in rows[:80]:
            lines.append("  /%-20s %s" % (c.get("name"), (c.get("description") or "")[:70]))
        return {"ok": True, "stdout": "\n".join(lines), "commands": rows,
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
