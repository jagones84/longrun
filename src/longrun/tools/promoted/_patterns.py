"""Shared key matcher for the promoted `search` actions (token optimization).

A `search` action takes `keys` — a comma-separated string (or a list) of patterns
where `*`/`?` are wildcards and matching is case-insensitive. A row matches when
ANY pattern matches ANY of its declared fields (OR), so `*git*,*time*` finds both.
The backend FILTERS and returns only the matches: this is the token-cheap
alternative to a full `list`, which ships every row.

This module is deliberately `_`-prefixed: the promoted-tool discovery skips files
whose basename starts with `_`, so a helper is never mis-read as a tool provider.
"""
import fnmatch


def parse_keys(keys):
    """`"*git*, *time*"` | `["git", "time"]` -> `["*git*", "*time*"]` (lowercased)."""
    if keys is None:
        return []
    raw = [str(k) for k in keys] if isinstance(keys, (list, tuple)) else str(keys).split(",")
    out = []
    for p in raw:
        p = p.strip().lower()
        if p:
            out.append(p)
    return out


def row_matches(row, keys, fields=("name", "id", "title", "description")):
    """True when `keys` is empty (no filter) or ANY pattern matches ANY field.

    Each pattern is tested against EACH field SEPARATELY — joining the fields into
    one string breaks an anchored wildcard (`*.md` matched nothing because the
    joined haystack ended with the kind, "…/x.md document"; measured live 2026-12-13).
    """
    pats = parse_keys(keys)
    if not pats:
        return True
    hay = {f: str(row.get(f) or "").lower() for f in fields}
    for p in pats:
        wild = "*" in p or "?" in p
        for val in hay.values():
            if fnmatch.fnmatchcase(val, p) if wild else (p in val):
                return True
    return False


def filter_rows(rows, keys, fields=("name", "id", "title", "description")):
    return [r for r in rows if row_matches(r, keys, fields)]


#: The one wording every `.list` description carries (the operator asked for the
#: list to stay but to SAY it is the token-heavy path).
DEPRECATED = ("DEPRECATED (token-heavy): prefer the matching `<namespace>.search` "
              "action with `keys` — it filters server-side and returns only matches.")
