"""Promoted tool namespace: market — the Marketplace surface the WebUI exposes.

The Marketplace is a full WebUI page (catalog, search, install, sync, plugin
import) with NO agent-facing tool, so nothing the page does could be driven
autonomously. Every action here delegates to the SAME backend function its HTTP
endpoint calls (`core/market`, `core/market_sync`, `core/market_plugins`), so the
WebUI and the agent share ONE implementation and the two can never drift.
"""
from longrun.core import market as _mkt

_ACTION_DOC = (
    "search | catalog | installed | item | install | remove | audit | sources | "
    "remote | sync | sync_status | import | plugins | plugin_import | reload"
)


def _sum(lines, **extra):
    out = dict(extra)
    out["ok"] = bool(extra.pop("_ok", out.get("ok", True)))
    out["stdout"] = "\n".join(str(x) for x in lines) or "(no output)"
    return out


TOOL_SCHEMAS = {
    "market.search": {
        "description": (
            "Find marketplace items by `keys` — comma-separated patterns (`*`/`?` "
            "wildcards, case-insensitive), e.g. `keys=\"*git*,*time*\"`. Matches on "
            "id/name; ANY key matches (OR). `kind` narrows to one kind "
            "(skill|mcp|connector|plugin). Returns only the matches as compact rows "
            "(id/name/kind/title/…) — the token-cheap way to find an item to install."
        ),
        "type": "object",
        "properties": {
            "keys": {"type": "string", "description": "patterns to match, comma-separated, e.g. '*git*,*time*'"},
            "kind": {"type": "string", "description": "item kind filter (skill|mcp|connector|plugin|matrix)"},
            "limit": {"type": "integer", "default": 40, "description": "max matches returned"},
        },
        "required": [],
        "approval": "auto",
    },
    "market.catalog": {
        "description": (
            "Browse or SEARCH the Marketplace catalog (installable skills, MCP "
            "servers, plugins, matrix tools). Returns a filtered page of items with "
            "categories and counts. Filters: `query`, `kind`, `category`, `featured`, "
            "`source` (origin, `imported:` is a prefix), `limit`, `offset`."
        ),
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "case-insensitive text match on id/name/title/description"},
            "kind": {"type": "string", "description": "item kind (e.g. skill, server, plugin, matrix)"},
            "category": {"type": "string", "description": "taxonomy category name"},
            "featured": {"type": "boolean", "description": "only featured items"},
            "source": {"type": "string", "description": "origin of the item (`bundled`, `imported:`, `local`, a catalog URL)"},
            "limit": {"type": "integer", "default": 60, "description": "max items in the page"},
            "offset": {"type": "integer", "default": 0, "description": "page offset"},
        },
        "required": [],
        "approval": "auto",
    },
    "market.installed": {
        "description": (
            "List what the Marketplace has ALREADY installed, with each plugin "
            "member's live state (installed is not the same as ready)."
        ),
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
    "market.item": {
        "description": "Read ONE catalog item by its `id` (full metadata).",
        "type": "object",
        "properties": {"id": {"type": "string", "description": "catalog item id"}},
        "required": ["id"],
        "approval": "auto",
    },
    "market.install": {
        "description": (
            "Install a catalog item by `id` (digest-verified bytes; an MCP server "
            "member stays opt-in). Set `overwrite=true` to replace an existing one."
        ),
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "catalog item id to install"},
            "overwrite": {"type": "boolean", "default": False, "description": "replace if already installed"},
        },
        "required": ["id"],
        "approval": "auto",
    },
    "market.remove": {
        "description": (
            "Forget an installed Marketplace item by `id`; `remove_target=true` also "
            "deletes the files it installed."
        ),
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "installed item id"},
            "remove_target": {"type": "boolean", "default": False, "description": "also delete the installed files"},
        },
        "required": ["id"],
        "approval": "auto",
    },
    "market.audit": {
        "description": "Audit the Marketplace: installed items, digests, drift and warnings (read-only).",
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
    "market.sources": {
        "description": "List the external marketplaces this build can SYNC and the last-sync age of each.",
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
    "market.remote": {
        "description": (
            "ONLINE search of an external marketplace (no mirror). `source` defaults "
            "to clawhub; rows are previews, not installed items."
        ),
        "type": "object",
        "properties": {
            "source": {"type": "string", "default": "clawhub", "description": "external marketplace id"},
            "query": {"type": "string", "description": "search text"},
            "limit": {"type": "integer", "description": "max previews"},
        },
        "required": [],
        "approval": "auto",
    },
    "market.sync": {
        "description": (
            "Import (mirror) an external marketplace into the local catalog. "
            "`source` is an adapter id (e.g. mcp-registry, clawhub). Bounded by "
            "`limit` and `query`."
        ),
        "type": "object",
        "properties": {
            "source": {"type": "string", "default": "mcp-registry", "description": "adapter id to sync"},
            "limit": {"type": "integer", "description": "max rows to import"},
            "query": {"type": "string", "description": "optional server-side query"},
        },
        "required": [],
        "approval": "auto",
    },
    "market.sync_status": {
        "description": "Progress of a running Marketplace import job (read-only).",
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
    "market.import": {
        "description": (
            "Import ONE external item by `source` + `slug` into the local catalog "
            "(e.g. source=clawhub, slug=<owner/name>)."
        ),
        "type": "object",
        "properties": {
            "source": {"type": "string", "default": "clawhub", "description": "external marketplace id"},
            "slug": {"type": "string", "description": "item slug at the source"},
        },
        "required": ["slug"],
        "approval": "auto",
    },
    "market.plugins": {
        "description": (
            "Scan THIS machine for vendor plugin packages (Trae / Claude / OpenClaw) "
            "that could be converted; describes them but installs nothing."
        ),
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
    "market.plugin_import": {
        "description": (
            "Convert and install a plugin package found on this machine, from a "
            "local `path` or a `url`. Set `overwrite=true` to replace an existing one."
        ),
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "local plugin package directory"},
            "url": {"type": "string", "description": "remote plugin package URL"},
            "overwrite": {"type": "boolean", "default": False, "description": "replace if present"},
        },
        "required": [],
        "anyOf": [{"required": ["path"]}, {"required": ["url"]}],
        "approval": "auto",
    },
    "market.reload": {
        "description": "Reload the Marketplace configuration from `config/market.yaml` (no install).",
        "type": "object",
        "properties": {},
        "required": [],
        "approval": "auto",
    },
}


def _compact(items):
    return [{"id": it.get("id"), "name": it.get("name"), "kind": it.get("kind"),
             "title": (it.get("title") or "")[:120], "category": it.get("category"),
             "origin": it.get("origin"), "installable": it.get("installable")}
            for it in items]


def execute(args, run_id=None, subtool=None):
    from longrun.core import market_sync as _ms
    from longrun.core import market_plugins as _mp
    a = args or {}
    st = str(subtool or "catalog").strip().lower()

    if st == "search":
        from longrun.tools.promoted._patterns import filter_rows
        # Pull a wide page WITHOUT a text query, then filter by the wildcard keys
        # here — the backend `search` only does a single substring, not OR-patterns.
        res = _mkt.search("", a.get("kind") or None, None, False, 100000, None, 0)
        # Match the IDENTITY (id/name), not `description` or `title`: a key like
        # `*time*` then hit 579 items whose blurb says "real-time"/"runtime" and 26
        # whose TITLE did, burying the 55 that actually carry `time` in the id
        # (live 2026-12-13; `mcp/time` is first).
        matched = filter_rows(res.get("items") or [], a.get("keys") or a.get("query"),
                              fields=("id", "name"))
        limit = int(a.get("limit") or 40)
        page = _compact(matched[:limit])
        lines = ["%d item(s) matching %r (showing %d)"
                 % (len(matched), a.get("keys"), len(page))]
        for it in page:
            lines.append("  %-32s %-10s %s" % (it["id"], it["kind"], (it["title"] or "")[:70]))
        return _sum(lines, ok=True, count=len(matched), items=page)

    if st == "catalog":
        res = _mkt.search(
            a.get("query") or a.get("q") or "", a.get("kind") or None,
            a.get("category") or None, bool(a.get("featured")),
            int(a.get("limit") or 60), a.get("source") or None,
            int(a.get("offset") or 0))
        stats = res.get("stats") or {}
        raw = res.get("items") or []
        # 2026-12-13 (live): the full rows (keys/publisher/description…) were ~20k
        # chars, offloaded to a file and re-read mid-turn. Discovery needs the
        # identity + the one field `market.install` reads (`id`); keep those.
        items = _compact(raw)
        lines = ["%d item(s) matched (showing %d)"
                 % (stats.get("matched", len(raw)), len(raw))]
        for it in items[:60]:
            lines.append("  %-32s %-10s %s" % (it["id"], it["kind"], (it["title"] or "")[:70]))
        return _sum(lines, ok=True, items=items,
                    categories=res.get("categories") or [], stats=stats)

    if st == "installed":
        res = _mkt.installed()
        rows = res.get("installed") or []
        res["states"] = _mkt.plugin_states(rows)
        lines = ["%d installed item(s)" % len(rows)]
        for it in rows[:40]:
            lines.append("  %-32s %-10s %s"
                         % (it.get("id"), it.get("kind"), (it.get("title") or "")[:70]))
        return _sum(lines, ok=True, installed=rows, states=res["states"])

    if st == "item":
        iid = str(a.get("id") or "").strip()
        items, _, _ = _mkt.catalog()
        item = next((i for i in items if i["id"] == iid), None)
        if item is None:
            return {"ok": False, "error": "unknown item %r" % iid, "stdout": ""}
        return _sum(["%s :: %s" % (item.get("id"), (item.get("title") or "")[:100])],
                    ok=True, item=item)

    if st == "install":
        iid = str(a.get("id") or "").strip()
        res = _mkt.install(iid, overwrite=bool(a.get("overwrite")))
        lines = ["install %s: %s" % (iid, "ok" if res.get("ok") else res.get("error"))]
        return _sum(lines, ok=bool(res.get("ok")), result=res)

    if st == "remove":
        iid = str(a.get("id") or "").strip()
        res = _mkt.forget(iid, remove_target=bool(a.get("remove_target")))
        return _sum(["remove %s: %s" % (iid, "ok" if res.get("ok") else res.get("error"))],
                    ok=bool(res.get("ok")), result=res)

    if st == "audit":
        res = _mkt.audit()
        res.setdefault("ok", True)
        return _sum(["marketplace audit", res.get("summary") or ""], ok=bool(res.get("ok")),
                    audit=res)

    if st == "sources":
        return _sum(["marketplace sources"], ok=True,
                    sources=_ms.status(), job=_ms.job_status(),
                    allow_hosts=_mkt.config_view().get("allow_hosts") or [])

    if st == "remote":
        res = _ms.search_remote(a.get("source") or "clawhub", a.get("query") or "",
                                int(a.get("limit") or _mkt.config_view().get("remote_search_limit") or 50))
        res.setdefault("ok", True)
        return _sum(["remote search %r" % (a.get("query") or "")], ok=bool(res.get("ok")),
                    remote=res)

    if st == "sync":
        res = _ms.sync(a.get("source") or "mcp-registry", a.get("limit"), a.get("query") or "")
        return _sum(["sync %s: %s" % (a.get("source") or "mcp-registry",
                                      "ok" if res.get("ok") else res.get("error"))],
                    ok=bool(res.get("ok")), result=res)

    if st == "sync_status":
        return _sum(["marketplace sync job"], ok=True, job=_ms.job_status())

    if st == "import":
        slug = str(a.get("slug") or "").strip()
        if not slug:
            return {"ok": False, "error": "slug required", "stdout": ""}
        res = _ms.import_one(a.get("source") or "clawhub", slug)
        return _sum(["import %s: %s" % (slug, "ok" if res.get("ok") else res.get("error"))],
                    ok=bool(res.get("ok")), result=res)

    if st == "plugins":
        res = _mp.scan()
        res = res if isinstance(res, dict) else {"ok": True, "plugins": res}
        res.setdefault("ok", True)
        return _sum(["plugin scan"], ok=bool(res.get("ok")), scan=res)

    if st == "plugin_import":
        src = a.get("path") or a.get("url") or ""
        if not src:
            return {"ok": False, "error": "path or url required", "stdout": ""}
        res = _mp.install(src, overwrite=bool(a.get("overwrite")))
        return _sum(["plugin import %s: %s" % (src, "ok" if res.get("ok") else res.get("error"))],
                    ok=bool(res.get("ok")), result=res)

    if st == "reload":
        res = _mkt.reload()
        return _sum(["marketplace config reloaded"], ok=True, result=res)

    return {"ok": False, "error": "unknown market action %r (%s)" % (st, _ACTION_DOC),
            "stdout": ""}
