"""Per-item context attribution — the ONE breakdown behind every surface.

`httpapi.context_items` already computes the per-CATEGORY token totals for a
session (system / tools / rules / skills / memory / plan / web / files /
other tool output / harness / conversation / overhead) with
`context_engine.count_tokens`. What it could not answer was the operator's
next question — WHICH items, inside each category, carry those tokens, and
in what order of impact:

  * the WebUI Context panel listed items with only an occurrence count
    (`self.tools ×9`) and no token number at all;
  * the agent's own `context` tool (`tools._context`, action=status)
    returned only the meter totals, no breakdown at all.

This module is the single source of truth both surfaces share:

  * `attribute_items(msgs)` walks the retained transcript ONCE with the
    SAME counter (`context_engine.count_tokens` over `wire_content`) and
    attributes every tool observation to the item that carried it: a tool
    name (grouped, as the panel's "Other" tab shows), the file a pending
    fs.* call was reading, the skill a pending skills.* call loaded, or
    the result entries inside a web observation.
  * `enrich_categories(cats, base)` stamps every item with
    {tokens, pct, count} and sorts every list strictly by tokens
    descending (ties: label ascending, so the order is deterministic).
  * `sort_breakdown(breakdown, base)` does the same for the category
    list itself and stamps each entry's pct.
  * `format_summary(items)` renders the same data as compact text lines
    for the `context` tool's stdout — the harness reads what the
    operator sees, never a second computation.

`base` is the TOTAL ACHIEVABLE — the model's context window (operator's
rule, 2026-12-18): every pct is a share of it, the SAME base as the
meter's own `pct`, so the parts add up to the headline "context X%" and
no part ever reads larger than the total. Before, a pct was the share of
the USED slice (they summed to 100%) and contradicted that headline —
the operator's screenshot showed a part at 30% beside a total of 3.6%.

Attribution honesty: a category total is the sum over whole messages and
sections (the existing accounting in `context_items`); an item total is
the sum over the observations paired to that item. Rules are counted
over the rule file's own text, which is what the prompt carries.

EXACTNESS (operator's rule, 2026-12-16): an item is listed ONLY when it
carries tokens > 0 in the CURRENT context. Item discovery in
`context_items` is mention-based (a path scan, a URL scan, a tool-call
scan over the transcript), while attribution is observation-based — the
gap produces phantoms: an offloaded tool output (`agent.offload_observation`
writes `NNN_grep.search.txt` and the transcript carries only a compact
reference to it) was listed as a File with 0 tokens, and a badge-image
URL mentioned in prose was listed as a Web item with 0 tokens. Neither
occupies context, so `enrich_categories` DROPS every zero-token item
before the lists are capped and counted: the panel (and the tab badges,
which are the list lengths) show exactly what is in context, nothing
else. Item sums therefore sit at or below their category total; they
never inflate it. And because `context_items` recomputes from the
retained transcript on every call, an item whose content a compaction
drops disappears from the lists on the next call — a surviving mention
in the summary text cannot resurrect it, because a mention attributes 0.
"""
import re

#: How many items per category the TEXT rendering lists (the structured
#: data always carries every item; only the human-readable digest caps).
TEXT_ITEMS_PER_CATEGORY = 10

_OBS = re.compile(r"^(?:\[harness\]\s+)?Observation for tool\s+([A-Za-z0-9_.\-]+)\s*:")
_CALL = re.compile(r'"tool"\s*:\s*"([A-Za-z0-9_.\-]+)"')
_ARG = re.compile(r'"(?:path|name|url|file)"\s*:\s*"([^"]{1,300})"')
# NOTE: the entry header anchor is (?:^|\s), not line-start only — the
# standard web wrapper prefixes the first result mid-line
# ("[web] exit=0\nstdout: 1. Foo\nhttp…"), and a line-start anchor
# silently lost that first result's tokens (found by pin 4b4227).
_WEB_ENTRY = re.compile(
    r"(?:^|\s)\s*\d+\.\s+([^\n]+)\n\s*(https?://\S+)(.*?)(?=(?:\n\s*\d+\.\s+[^\n]+\n\s*https?://)|\Z)",
    re.S)
_URL = re.compile(r"https?://\S+")
# The harness's own attachment record (same block httpapi discovery reads):
# an attached file IS carried — the preamble line is its record in the
# transcript (and image pixels ride the wire via that record), so the
# line's tokens belong to the file item, exactly as a rule file's own
# text belongs to the rule item. Content read later via fs.read adds to
# the same item. A prose MENTION of a path gets nothing.
_ATTACH_BLOCK = re.compile(
    r"(?m)^The user attached the following[^\n]*\n((?:-[^\n]*(?:\n|$))+)")
_ATTACH_LINE = re.compile(r"^-\s+file:\s*(.+?)\s*$")
_SKILL_LINE = re.compile(r"^\s{2,}([A-Za-z0-9][A-Za-z0-9_.\-]{2,})\s+::\s+", re.M)

_FS_TOOLS = ("fs.read", "fs.write", "fs.edit")


def _sort_key(item):
    return (-(item.get("tokens") or 0), str(item.get("label") or ""))


def sort_items(items):
    """One list, strictly by tokens descending; label ascending on ties."""
    return sorted(items or [], key=_sort_key)


def sort_breakdown(breakdown, base):
    """Category entries sorted by impact, each stamped with its pct.

    `base` is the denominator the pct is a share of — the context WINDOW
    (total achievable) — so the parts sum to the meter's own `pct`.
    """
    base = base or 0
    out = []
    for entry in breakdown or []:
        e = dict(entry)
        e["pct"] = round((e.get("tokens") or 0) / base * 100, 1) if base else 0.0
        out.append(e)
    out.sort(key=lambda e: (-(e.get("tokens") or 0), str(e.get("label") or "")))
    return out


def attribute_items(msgs):
    """Per-item token attribution over the retained transcript.

    Returns {"tools": {tool: tokens}, "files": {path: tokens},
    "skills": {name: tokens}, "web": {url: tokens}} — every value counted
    with `context_engine.count_tokens` over the SAME wire content the
    category accounting in `context_items` walks, so the two can never
    disagree about the estimator.
    """
    from longrun.model import context_engine
    tools, files, skills, web = {}, {}, {}, {}
    pending = {}   # tool name -> the salient arg of its latest call

    def _add(bucket, key, n):
        if key and n:
            bucket[key] = bucket.get(key, 0) + n

    for m in msgs or []:
        c = context_engine.wire_content(m)
        c = c if isinstance(c, str) else ("" if c is None else str(c))
        if not c:
            continue
        for block in _ATTACH_BLOCK.finditer(c):
            for line in block.group(1).splitlines():
                am = _ATTACH_LINE.match(line)
                if am:
                    _add(files, am.group(1),
                         context_engine.count_tokens(line))
        mo = _OBS.match(c)
        if mo:
            tool = mo.group(1)
            n = context_engine.count_tokens(c)
            _add(tools, tool, n)
            arg = pending.get(tool)
            if tool in _FS_TOOLS and arg:
                _add(files, arg, n)
            elif tool == "skills" or tool.startswith("skills."):
                if arg:
                    _add(skills, arg, n)
                for line in c.splitlines():
                    lm = _SKILL_LINE.match(line)
                    if lm:
                        _add(skills, lm.group(1),
                             context_engine.count_tokens(line))
            elif tool == "web" or tool.startswith("web."):
                entries = list(_WEB_ENTRY.finditer(c))
                if entries:
                    for em in entries:
                        _add(web, em.group(2).strip().rstrip(".,)"),
                             context_engine.count_tokens(em.group(0)))
                elif arg:
                    _add(web, arg, n)
            continue
        # not an observation: remember each tool call's salient argument so
        # the observation that follows can be paired to its item, and count
        # any bare URL's own line for the web list.
        for call in _CALL.finditer(c):
            am = _ARG.search(c, call.end(), call.end() + 600)
            if am:
                pending[call.group(1)] = am.group(1)
        for line in c.splitlines():
            for um in _URL.finditer(line):
                _add(web, um.group(0).strip().rstrip(".,)"),
                     context_engine.count_tokens(line))
    return {"tools": tools, "files": files, "skills": skills, "web": web}


def enrich_categories(cats, attribution, base, rule_tokens=None):
    """Stamp every item with tokens/pct/count, DROP zero-token items
    (mentions that carry no context — see the module docstring), and
    sort each list by impact.

    `cats` is the {skills, rules, web, files, other} mapping
    `context_items` built; `attribution` comes from `attribute_items`;
    `base` is the context WINDOW every pct is a share of (the same total
    achievable the meter's `pct` uses); `rule_tokens` maps a rule file
    path to the tokens its own text measures (rules ride the system
    prompt, not the transcript, so they are attributed from source).
    Mutates and returns `cats`.
    """
    base = base or 0
    rule_tokens = rule_tokens or {}
    for kind, items in (cats or {}).items():
        for it in items or []:
            if kind == "other":
                tok = (attribution.get("tools") or {}).get(it.get("label"), 0)
            elif kind == "files":
                tok = (attribution.get("files") or {}).get(it.get("path"), 0)
            elif kind == "skills":
                tok = (attribution.get("skills") or {}).get(it.get("label"), 0)
            elif kind == "web":
                tok = (attribution.get("web") or {}).get(it.get("url"), 0)
            elif kind == "rules":
                tok = rule_tokens.get(it.get("path"), 0)
            else:
                tok = 0
            it.setdefault("kind", kind)
            it["tokens"] = int(tok or 0)
            it["pct"] = round(it["tokens"] / base * 100, 1) if base else 0.0
            it.setdefault("count", 1)
        # EXACTNESS: keep only items that actually carry context NOW.
        # A discovered-but-unattributed item (tokens == 0) is a mention,
        # not content — an offload reference, a prose URL, a tool whose
        # observation a compaction already dropped. Listing it would
        # claim context the session does not hold.
        cats[kind] = sort_items([it for it in items if it["tokens"] > 0])
    return cats


def format_summary(items, per_category=TEXT_ITEMS_PER_CATEGORY):
    """Compact text digest of a `context_items` result.

    Categories first (sorted by impact, with tokens + pct of the context
    WINDOW), then the items of every non-empty category in the same
    order — the harness answering "what is filling my context, by type
    and by item" reads exactly what the panel renders.
    """
    if not items or items.get("available") is False:
        return "context breakdown: unavailable"
    total = items.get("tokens_total") or 0
    budget = items.get("budget_tokens") or 0
    if budget:
        lines = ["context breakdown: %d tokens of %d window (%.1f%%)"
                 % (total, budget, items.get("pct") or 0.0)]
    else:
        lines = ["context breakdown: %d tokens total" % total]
    for b in items.get("breakdown") or []:
        lines.append("  %-22s %6d tok  %5.1f%%" % (
            b.get("label") or b.get("key") or "?", b.get("tokens") or 0,
            b.get("pct") or 0.0))
    cats = items.get("categories") or {}
    for kind in ("rules", "files", "skills", "web", "other"):
        rows = cats.get(kind) or []
        if not rows:
            continue
        lines.append("  [%s]" % kind)
        for it in rows[:per_category]:
            cnt = it.get("count")
            suffix = " ×%d" % cnt if kind == "other" and cnt else ""
            lines.append("    %-28s %6d tok  %5.1f%%%s" % (
                str(it.get("label") or it.get("path") or "?")[:28],
                it.get("tokens") or 0, it.get("pct") or 0.0, suffix))
        if len(rows) > per_category:
            lines.append("    … +%d more" % (len(rows) - per_category))
    return "\n".join(lines)
