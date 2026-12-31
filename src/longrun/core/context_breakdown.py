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
the sum over the observations paired to that item.

EXACT ITEM SUMS (2026-12-20, operator: "the slices do not match their
itemizations" — Web/search slice 47k vs ONE itemized source at 163 tok;
Rules slice 2,321 vs items 3,497; Files tab empty under a 23,473 slice):
the two accountings are ONE partition of the context — every carried
token sits in exactly one category, and inside a category in exactly one
item or in the category's explicit remainder. So the category walk in
`context_items` and `attribute_items` share the per-line carve-outs
(`line_carve_tokens`: bare-URL lines belong to web, attachment preamble
lines to files — the same lines the item attribution credits), the web
entry parsers cover BOTH result formats the backends emit (the numbered
"1. Title\nURL" wrapper and the search backend's "[wN] Title\n   URL"),
file keys are canonicalized to the resolved paths discovery lists, and
rule items are what the rendered rules block carries for each file (a
project file's inlined body plus its index lines; a global file earns
only its index lines — its text rides the static prompt sections, so
crediting every rule item with its file's whole text claimed tokens
outside the slice).
Whatever a category carries that no named item explains is appended by
`reconcile_categories` as ONE `unitemized` remainder item, so
sum(items) == slice for every itemized category — never a silent gap,
never a number from nowhere.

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
import os
import re

#: How many items per category the TEXT rendering lists (the structured
#: data always carries every item; only the human-readable digest caps).
TEXT_ITEMS_PER_CATEGORY = 10

_OBS = re.compile(r"^(?:\[harness\]\s+)?Observation for tool\s+([A-Za-z0-9_.\-]+)\s*:")
_CALL = re.compile(r'"tool"\s*:\s*"([A-Za-z0-9_.\-]+)"')
_ARG = re.compile(r'"(?:path|name|url|file|query)"\s*:\s*"([^"]{1,300})"')
# NOTE: the entry header anchor is (?:^|\s), not line-start only — the
# standard web wrapper prefixes the first result mid-line
# ("[web] exit=0\nstdout: 1. Foo\nhttp…"), and a line-start anchor
# silently lost that first result's tokens (found by pin 4b4227).
_WEB_ENTRY = re.compile(
    r"(?:^|\s)\s*\d+\.\s+([^\n]+)\n\s*(https?://\S+)(.*?)(?=(?:\n\s*\d+\.\s+[^\n]+\n\s*https?://)|\Z)",
    re.S)
# The search backend's OWN format (measured live 2026-12-20): entries are
# "[wN] Title\n   URL\n   body" — the numbered parser above matched NONE
# of them, so every real search attributed 0 and the web slice (47k on
# the operator's session) had no itemized source at all.
_WEB_ENTRY_W = re.compile(
    r"\[w\d+\]\s+([^\n]+)\n\s*(https?://\S+)(.*?)(?=\n\[w\d+\]\s|\Z)",
    re.S)
_URL = re.compile(r"https?://\S+")


def _url_key(u):
    """One canonical key for a web item: the URL as discovery lists it.
    Surrounding prose punctuation (quotes, brackets, commas) is not part
    of the address — a key mismatch here silently zeroed real items."""
    return (u or "").strip().rstrip('.,)"\'<>]}')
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


def attribute_items(msgs, ws=None, repo=None):
    """Per-item token attribution over the retained transcript.

    Returns {"tools": {tool: tokens}, "files": {path: tokens},
    "skills": {name: tokens}, "web": {url: tokens}} — every value counted
    with `context_engine.count_tokens` over the SAME wire content the
    category accounting in `context_items` walks, so the two can never
    disagree about the estimator.

    File keys are canonicalized to the RESOLVED path discovery lists
    (a relative call arg resolved against `ws`, then `repo` — the same
    order `httpapi._record_file` uses): keyed by the raw arg, an item
    whose read was called as "docs/ARCHITECTURE.md" never matched its
    listed absolute path and the whole Files tab emptied while the slice
    carried the tokens.
    """
    from longrun.model import context_engine
    tools, files, skills, web = {}, {}, {}, {}
    # tool name -> FIFO queue of salient args of calls not yet observed.
    # A batch emits several calls to the SAME tool before any observation
    # (e.g. two fs.read in one batch); a single slot per tool overwrote the
    # first call, so every observation credited the LAST file and the
    # earlier files vanished from the Files tab while their tokens stayed
    # in the slice (remainder). Observations arrive in call order, so
    # pop(0) pairs each observation with its own call.
    pending = {}   # tool name -> [salient arg, ...] in call order

    def _add(bucket, key, n):
        if key and n:
            bucket[key] = bucket.get(key, 0) + n

    def _canon(p):
        if not p or os.path.isabs(p):
            return p
        for base in (ws, repo):
            if base:
                cand = os.path.join(base, p)
                if os.path.isfile(cand):
                    return cand
        return p

    for m in msgs or []:
        c = context_engine.wire_content(m)
        c = c if isinstance(c, str) else ("" if c is None else str(c))
        if not c:
            continue
        mo = _OBS.match(c)
        if mo:
            tool = mo.group(1)
            n = context_engine.count_tokens(c)
            _add(tools, tool, n)
            _q = pending.get(tool) or []
            arg = _q.pop(0) if _q else None
            if tool in _FS_TOOLS and arg:
                _add(files, _canon(arg), n)
            elif tool == "skills" or tool.startswith("skills."):
                if arg:
                    _add(skills, arg, n)
                else:
                    # a LIST output (no single skill was called): each
                    # `name ::` line is that skill's share. Never BOTH —
                    # the observation would be counted twice.
                    for line in c.splitlines():
                        lm = _SKILL_LINE.match(line)
                        if lm:
                            _add(skills, lm.group(1),
                                 context_engine.count_tokens(line))
            elif tool == "web" or tool.startswith("web."):
                # ONE format per observation — the search backend's
                # "[wN]" entries or the numbered wrapper's; a hybrid
                # parse would double-count the overlap.
                entries = (list(_WEB_ENTRY_W.finditer(c))
                           or list(_WEB_ENTRY.finditer(c)))
                if entries:
                    for em in entries:
                        _add(web, _url_key(em.group(2)),
                             context_engine.count_tokens(em.group(0)))
                elif arg:
                    _add(web, _url_key(arg), n)
            continue
        # not an observation: attachment preamble lines belong to their
        # file items (the category walk carves the same lines into the
        # files slice — `line_carve_tokens`); remember each tool call's
        # salient argument so the observation that follows can be paired
        # to its item; and count any bare URL's own line for the web list.
        for block in _ATTACH_BLOCK.finditer(c):
            for line in block.group(1).splitlines():
                am = _ATTACH_LINE.match(line)
                if am:
                    _add(files, _canon(am.group(1)),
                         context_engine.count_tokens(line))
        for call in _CALL.finditer(c):
            am = _ARG.search(c, call.end(), call.end() + 600)
            if am:
                pending.setdefault(call.group(1), []).append(am.group(1))
        for line in c.splitlines():
            if _CALL.search(line):
                continue   # a tool-call line is not web content (see
                # `line_carve_tokens` — the walk applies the same rule)
            um = _URL.search(line)
            if um:
                # the line is credited ONCE, to its first URL — crediting
                # every URL on the line with the whole line double-counted
                # it (and the category walk carves the line in only once).
                _add(web, _url_key(um.group(0)),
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
    path to the tokens of its share of the rendered rules block (its
    inlined body plus its index lines — see `context_items`).

    SYNTHESIS (2026-12-20): attribution is the observation-based truth
    and discovery is mention-based, so discovery can MISS an item the
    attribution proves carried — a file read by a relative path (the
    path scan needs a leading slash), a skill whose read output was
    offloaded (only its name survives, in the call). Such an item is
    synthesized from its attribution key (files: every token-bearing
    attributed path, flagged `exists` so a file deleted/moved after the
    read is shown non-clickable instead of folded into the remainder;
    web: only for http(s) keys — a search-query key is not a source),
    so a tab shows everything its slice carries, not just what the
    scans happened to see.
    Mutates and returns `cats`.
    """
    base = base or 0
    rule_tokens = rule_tokens or {}
    for kind, items in (cats or {}).items():
        items = list(items or [])
        for it in items:
            if kind == "other":
                tok = (attribution.get("tools") or {}).get(it.get("label"), 0)
            elif kind == "files":
                tok = (attribution.get("files") or {}).get(it.get("path"), 0)
                if it.get("path"):
                    it["exists"] = os.path.isfile(it["path"])
            elif kind == "skills":
                tok = (attribution.get("skills") or {}).get(it.get("label"), 0)
            elif kind == "web":
                tok = (attribution.get("web") or {}).get(it.get("url"), 0)
            elif kind == "rules":
                tok = rule_tokens.get(it.get("path"), 0)
            else:
                # A category itemized OUTSIDE the transcript attribution —
                # the system prompt sections, the memory/plan blocks, the
                # harness/conversation walk, measured overhead — arrives with
                # its token count already stamped by `context_items`. Keep it;
                # only the transcript-attributed kinds are recomputed from
                # `attribution` (there is no observation to pair them to).
                tok = it.get("tokens") or 0
            it.setdefault("kind", kind)
            it["tokens"] = int(tok or 0)
            it["pct"] = round(it["tokens"] / base * 100, 1) if base else 0.0
            it.setdefault("count", 1)
        if kind in ("files", "web", "skills"):
            have = {it.get("path") if kind == "files"
                    else it.get("url") if kind == "web"
                    else it.get("label") for it in items}
            for key, tok in (attribution.get(kind) or {}).items():
                if not tok or key in have:
                    continue
                if kind == "files":
                    # Itemize every token-bearing attributed path, even one
                    # deleted/moved since the read: its observation still
                    # carries tokens. `exists` lets the UI render it
                    # non-clickable instead of a broken data-open.
                    items.append({"label": os.path.basename(key),
                                  "path": key,
                                  "exists": os.path.isfile(key)})
                elif kind == "web":
                    if not key.startswith(("http://", "https://")):
                        continue
                    items.append({"label": key, "url": key})
                else:
                    items.append({"label": key})
                it = items[-1]
                it["kind"] = kind
                it["tokens"] = int(tok)
                it["pct"] = (round(it["tokens"] / base * 100, 1)
                             if base else 0.0)
                it["count"] = 1
        # EXACTNESS: keep only items that actually carry context NOW.
        # A discovered-but-unattributed item (tokens == 0) is a mention,
        # not content — an offload reference, a prose URL, a tool whose
        # observation a compaction already dropped. Listing it would
        # claim context the session does not hold.
        cats[kind] = sort_items([it for it in items if it["tokens"] > 0])
    return cats


def line_carve_tokens(c):
    """(url_line_tokens, attach_line_tokens) for ONE non-observation
    message — the per-line carve-outs the category walk in
    `context_items` and `attribute_items` must agree on EXACTLY, or the
    slices and the itemizations partition the same message differently:
    a bare-URL line's tokens sit in the WEB slice (credited there to the
    line's first URL item), an attachment preamble line's tokens in the
    FILES slice (credited to that file's item). Both counts use the same
    counter over the same lines, so the carve-out and the credit are the
    same number by construction.
    """
    from longrun.model import context_engine
    url_tok = 0
    for line in c.splitlines():
        if _URL.search(line) and not _CALL.search(line):
            # a tool-CALL line is not web content (its tokens stay with
            # the conversation) — the attribution applies the same rule.
            url_tok += context_engine.count_tokens(line)
    attach_tok = 0
    for block in _ATTACH_BLOCK.finditer(c):
        for line in block.group(1).splitlines():
            if _ATTACH_LINE.match(line):
                attach_tok += context_engine.count_tokens(line)
    return url_tok, attach_tok


#: The ONE remainder item per itemized category: what the category
#: carries that no named item explains (search-observation wrappers, the
#: rules index's shared prose, the skills prompt section, an observation
#: whose call a compaction dropped). It is a real row with real tokens —
#: the alternative is a slice the tab cannot account for.
RESIDUAL_LABELS = {
    "system": "System prompt — other text",
    "tools": "Tool schemas — not split by tool",
    "rules": "Rules index — shared prompt text",
    "skills": "Skills section — unattributed output",
    "memory": "Memory block — unattributed share",
    "plan": "Plan / task list — unattributed share",
    "web": "Web output — not split by source",
    "files": "File reads — not split by file",
    "other": "Tool output — not split by tool",
    "harness": "Harness messages — not split",
    "conversation": "Conversation — not split",
    "overhead": "Measured overhead — router count vs estimator",
}


def reconcile_categories(cats, totals, base):
    """Fold each itemized category's unattributed share into ONE explicit
    `unitemized` remainder item, so sum(items) == the category slice
    EXACTLY for every category in `totals` ({kind: slice tokens}).

    Runs AFTER the list caps in `context_items`: a capped-away tail folds
    into the remainder too, so the lists the tabs actually render are the
    ones that sum. A category whose items already cover the slice (or
    exceed it — a defect the pins guard) is left untouched.
    """
    base = base or 0
    # the category's key field, present-but-empty on the remainder so
    # consumers keying items by it (panel dicts, `in` checks, the
    # renderer's truthiness branches) see a stable shape: the
    # remainder is not a file and not a page, and must never open as one.
    _KEY_FIELD = {"web": "url", "files": "path", "rules": "path"}
    for kind, total in (totals or {}).items():
        items = list((cats or {}).get(kind) or [])
        diff = int(total or 0) - sum(int(it.get("tokens") or 0) for it in items)
        if diff > 0:
            item = {
                "kind": kind,
                "label": RESIDUAL_LABELS.get(kind, "Unattributed remainder"),
                "tokens": diff,
                "pct": round(diff / base * 100, 1) if base else 0.0,
                "count": 1,
                "unitemized": True,
            }
            if kind in _KEY_FIELD:
                item[_KEY_FIELD[kind]] = ""
            items.append(item)
            cats[kind] = sort_items(items)
    return cats


def format_summary(items, per_category=TEXT_ITEMS_PER_CATEGORY):
    """Compact text digest of a `context_items` result.

    Categories first (sorted by impact, with tokens + pct of the context
    WINDOW), then the items of EVERY non-empty category in the same order —
    the harness answering "what is filling my context, by type and by item"
    reads exactly what the panel renders. 2026-12-25: every category is
    itemized now (system / tools / memory / plan / harness / conversation /
    overhead too, not just the five that had a tab), so the loop walks the
    breakdown's own keys instead of a fixed five.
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
    for b in items.get("breakdown") or []:
        kind = b.get("key")
        rows = cats.get(kind) or []
        if not rows:
            continue
        lines.append("  [%s]" % (b.get("label") or kind))
        for it in rows[:per_category]:
            cnt = it.get("count")
            suffix = " ×%d" % cnt if cnt and cnt > 1 else ""
            lines.append("    %-28s %6d tok  %5.1f%%%s" % (
                str(it.get("label") or it.get("path") or "?")[:28],
                it.get("tokens") or 0, it.get("pct") or 0.0, suffix))
        if len(rows) > per_category:
            lines.append("    … +%d more" % (len(rows) - per_category))
    return "\n".join(lines)
