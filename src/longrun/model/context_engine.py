#!/usr/bin/env python3
"""Longrun context engineering — v0.3 compaction / token budget / retrieval.

Builds the LLM message list for chat from a session transcript under a token
budget:

  1. the system prompt always stays (uncompacted);
  2. the most recent `keep_recent` messages stay verbatim;
  3. older messages are *compacted* (extractive merge: role + truncated first
     line) into a single synthetic `system` summary block;
  4. relevant memories are *retrieved* (semantic or keyword via memory.search)
     and injected as a separate system block, so answers can use knowledge from
     previous sessions.

`preview()` runs the same pipeline without calling the model — it is what
`POST /api/context/preview` and the `longrun_context` MCP tool expose as
evidence (message counts, estimated tokens in/out, retrieved memory hits).
"""

import os
import re

from longrun.model import context_limits as ctx_limits

# JAG-261: fallback budget when NOTHING is known about the model (no alias, no
# live window). The fleet runs 256k-window models, so assuming 256k avoids the
# old 32768 fallback that compacted far too early. A real window (JAG-259) still
# wins whenever it is available.
# 2026-11-05: all three are `config/tools.yaml` -> `limits:` (no literals).
DEFAULT_BUDGET = ctx_limits.limit("context_budget")
DEFAULT_KEEP_RECENT = ctx_limits.limit("context_keep_recent")
RETRIEVAL_TOP_K = ctx_limits.limit("context_retrieval_k")

# M7: stable summary-block labels. The LLM path stamps SUMMARY_PREFIX; the local
# extractive fallback keeps its legacy EXTRACTIVE_PREFIX (older transcripts and
# `httpapi.compact_session` already emit that form). Both are recognised when
# splitting a previous summary off the next compaction window, so summaries are
# carried forward instead of re-summarized (no summary-of-summary drift).
SUMMARY_PREFIX = "Earlier conversation (summary):\n"
EXTRACTIVE_PREFIX = "Earlier conversation (compacted):\n"
_SUMMARY_PREFIXES = (SUMMARY_PREFIX, EXTRACTIVE_PREFIX)
# 2026-12-13: the smallest summary the verbatim-window shrink must leave room for
# (tokens) and the note prefixed to a summary trimmed to fit that window. A budget
# below `keep_recent + _MIN_SUMMARY_TOKENS` cannot keep the verbatim window anyway,
# so the shrink is skipped there and the summary (with its anchors) survives.
_MIN_SUMMARY_TOKENS = 256
_TRIM_NOTE = "…[summary trimmed to fit the verbatim window]\n"
# M7: cap on the COMBINED (carried + fresh) summary body. It MUST track the
# summary OUTPUT bound the operator actually ships (`summarizer.output_max_chars`
# in `config/compaction.yaml`, overridable by `compaction.local.yaml`). The old
# literal `6000` mirrored only the SHIPPED DEFAULT and silently IGNORED a raised
# cap — measured live 2026-12-02: effective 20000 vs code 6000, so the carried
# summary was truncated on every compaction and context the operator asked to keep
# was lost. Pruned from the front (most-recent bullets win — same policy as the
# summarizer instruction).
_COMBINED_SUMMARY_FALLBACK = 6000


def combined_summary_cap():
    """The effective cap on the COMBINED summary body — the ONE source of truth.

    It is the summarizer's OWN output bound (`rllm.SUMMARIZER_OUTPUT_CHARS`, itself
    read from `config/compaction.yaml` / `compaction.local.yaml`), so the carried
    block can never outgrow what the summarizer is allowed to write, and a raised
    `output_max_chars` is honoured without a code edit.
    """
    try:
        from longrun.model import rllm
        return max(1, int(rllm.SUMMARIZER_OUTPUT_CHARS))
    except Exception:  # pragma: no cover — never let config load break compaction
        return _COMBINED_SUMMARY_FALLBACK


def __getattr__(name):
    # PEP 562: `COMBINED_SUMMARY_MAX_CHARS` stays readable (legacy callers/tests)
    # but resolves from the LIVE policy, never a frozen literal — the same pattern
    # `rllm` uses for its legacy constants.
    if name == "COMBINED_SUMMARY_MAX_CHARS":
        return combined_summary_cap()
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def strip_analysis_scratchpad(text):
    """Remove the summarizer's <analysis> scratchpad from a summary body.

    The shipped instruction (config/compaction.yaml) has the model write its
    reasoning in an <analysis> block FIRST, on the promise that "that block is
    stripped before this summary is inserted" — measured live 2026-12-15
    (session muse-live-ui) the block reached the persisted transcript
    unstripped: 848 chars of scratchpad ahead of the sections. Only the HEAD
    (before the first '## ' section heading) is touched: the scratchpad lives
    there by contract, while an <analysis> quoted inside the sections is
    content, not scratchpad. No block in the head -> the text comes back
    byte-identical (the carried-block cooldown depends on that no-op).
    """
    if not isinstance(text, str) or "<analysis>" not in text:
        return text
    head, sep, tail = text.partition("\n## ")
    if "<analysis>" not in head:
        return text
    out = head
    while True:
        i = out.find("<analysis>")
        if i < 0:
            break
        j = out.find("</analysis>", i)
        if j < 0:
            out = out[:i]
            break
        out = out[:i] + out[j + len("</analysis>"):]
    new_head = out.strip()
    if sep:
        return (new_head + "\n\n" if new_head else "") + "## " + tail
    return new_head


def _summary_body(content):
    """Return the body after a known summary prefix, or None."""
    if not isinstance(content, str):
        return None
    for prefix in _SUMMARY_PREFIXES:
        if content.startswith(prefix):
            return content[len(prefix):]
    return None


def _is_summary_block(msg):
    return (isinstance(msg, dict) and msg.get("role") == "system"
            and _summary_body(msg.get("content") or "") is not None)


def _is_effective_turn(msg):
    """A turn worth sending to the summarizer (skips scaffolding/noise)."""
    if not isinstance(msg, dict):
        return False
    role = msg.get("role", "?")
    if role == "system":
        return False
    content = msg.get("content") or ""
    if not isinstance(content, str):
        content = str(content)
    content = content.strip()
    return bool(content) and not content.startswith("[harness]")


def count_tokens(text):
    """Same ~4 chars/token proxy the harness uses for accounting.

    JAG-238: a stored message may carry a non-string `content` (a client POSTed
    `{"message": 123}` — `/api/chat` used to persist any truthy value). `len()` on
    an int raised TypeError inside `/api/context`, which dropped the connection
    (the UI then kept showing the PREVIOUS session's meter). Coerce to str here so
    every caller is safe.
    """
    if not text:
        return 0
    if not isinstance(text, str):
        text = str(text)
    return max(1, len(text) // 4)


def _msgs_tokens(msgs):
    return sum(count_tokens(m.get("content", "")) for m in msgs)


# F6: the LLM summary keeps the narrative; the recurring DETAILS a long task needs
# to continue (paths, commands, pinned versions) are extracted MECHANICALLY from
# the turns being compacted. Measured on 35 SWE-bench repairs and 14 summarizer
# backbones: LLM summaries retain <=16.0% of recurring details, a mechanical
# anchor index 79.1% (papers/compactbench_2610.31710.txt:33-43, table 4 note
# :1337-1339 keeps "at most 40 sorted values per kind"). Bounded so it can never
# crowd the summary itself.
ANCHOR_PREFIX = "ANCHORS (mechanical, from the compacted turns):"
ANCHOR_MAX_ITEMS = 40
ANCHOR_ITEM_CHARS = 80
ANCHOR_MAX_CHARS = 3000
_ANCHOR_PATH = re.compile(r"(?<![\w./-])((?:\.{0,2}/)?(?:[\w.-]+/)+[\w.-]+)(?![\w./-])")
_ANCHOR_CMD = re.compile(r"(?m)^\s*[\$>]\s+(\S[^\n]{0,79})$")
_ANCHOR_PIN = re.compile(r"\b([A-Za-z0-9_.-]+==[0-9][A-Za-z0-9_.*+!-]*)")


def anchors_block(messages, exclude=""):
    """Deterministic detail block for the turns being compacted ("" when none).

    Only what a regex can prove: relative PATHS, `$`/`>` COMMANDS and pinned
    VERSIONS (`pkg==1.2.3`). Items already present in `exclude` (the summary body
    being carried forward) are dropped, so a second compaction cannot pile up the
    same anchors. Order is first appearance, which keeps the block stable for the
    same input (a test pins that).
    """
    kinds = (("paths", _ANCHOR_PATH), ("commands", _ANCHOR_CMD), ("pins", _ANCHOR_PIN))
    seen, out = {}, []
    for m in messages or []:
        if not isinstance(m, dict) or _is_summary_block(m):
            continue
        text = m.get("content") or ""
        if not isinstance(text, str):
            text = str(text)
        if not text.strip():
            continue
        for kind, rx in kinds:
            for hit in rx.findall(text):
                item = " ".join(str(hit).split())[:ANCHOR_ITEM_CHARS]
                if not item or item in exclude:
                    continue
                bucket = seen.setdefault(kind, [])
                if len(bucket) >= ANCHOR_MAX_ITEMS or item in bucket:
                    continue
                bucket.append(item)
    for kind, _rx in kinds:
        if seen.get(kind):
            out.append("  %s: %s" % (kind, ", ".join(seen[kind])))
    if not out:
        return ""
    block = ANCHOR_PREFIX + "\n" + "\n".join(out)
    return block[:ANCHOR_MAX_CHARS]


# Folio (arXiv:2611.16627): the context manager keeps linked levels — a turn note,
# a runtime EVENT MANIFEST of every call, and the source records. Longrun had the
# note (summary) and the sources (cards on disk) but no manifest in the compacted
# view, so a failure older than `keep_recent` survived only as prose the summarizer
# is free to drop. The manifest is mechanical: tool, verdict, exit code, first error
# — no model call.
MANIFEST_PREFIX = ("MANIFEST (mechanical, from the tool cards of the compacted turns; "
                   "#<handle> reads one back with `sessions card`):")
MANIFEST_MAX = 20
MANIFEST_FAIL_MAX = 5
MANIFEST_CHARS = 2000


def _card_failed(card):
    try:
        return (card.get("ok") is False
                or card.get("exit_code") not in (None, 0))
    except Exception:  # noqa: BLE001 — a malformed card is not a failure claim
        return False


def card_handle(card):
    """Stable short handle of a tool card: its id, else its persist ts.

    Cards minted from round 10 carry `id`; a legacy card (or one persisted by an
    older process still running) has none, and `t<ms>` is still unique per card.
    `stores.card_by_handle` accepts both, so the manifest never prints a handle
    it cannot dereference (Folio L2 -> L3, arXiv:2611.16627).
    """
    try:
        cid = str((card or {}).get("id") or "").strip()
        if cid:
            return cid
        ts = float((card or {}).get("ts") or 0)
        return ("t%d" % int(round(ts * 1000))) if ts else ""
    except (TypeError, ValueError, AttributeError):
        return ""


def manifest_block(cards, until=None, exclude=""):
    """Deterministic tool-call record for a compacted transcript ("" when none).

    The last `MANIFEST_MAX` cards, PLUS up to `MANIFEST_FAIL_MAX` failures that
    the window would have pushed out — a failure is the one row a summary must
    not lose. `until` drops a card created AFTER the compacted turns (it belongs
    to the verbatim window, not to the summary).
    """
    rows = []
    for c in cards or []:
        if not isinstance(c, dict):
            continue
        tool = str(c.get("tool") or "").strip()
        if not tool:
            continue
        try:
            ts = float(c.get("ts") or 0)
        except (TypeError, ValueError):
            ts = 0.0
        if until is not None and ts > until:
            continue
        rows.append((ts, c, tool))
    if not rows:
        return ""
    rows.sort(key=lambda r: r[0])
    tail = rows[-MANIFEST_MAX:]
    old_fails = [r for r in rows[:-MANIFEST_MAX] if _card_failed(r[1])]
    chosen = old_fails[-MANIFEST_FAIL_MAX:] + tail
    seen, out = set(), []
    for ts, c, tool in chosen:
        key = (ts, tool, c.get("exit_code"), c.get("ok"))
        if key in seen:
            continue
        seen.add(key)
        if not _card_failed(c):
            line = tool + " ok"
        else:
            line = tool + " FAILED"
            code = c.get("exit_code")
            if code not in (None, ""):
                line += " (exit=%s)" % code
            err = " ".join(str(c.get("error") or "").split())
            if err:
                line += ": " + err[:80]
        if line in exclude:
            continue
        h = card_handle(c)
        out.append("  #%s %s" % (h, line) if h else "  " + line)
    if not out:
        return ""
    return (MANIFEST_PREFIX + "\n" + "\n".join(out))[:MANIFEST_CHARS]


# Protocol-preserving split (round 87; source S-2026-11-18-008 "Protocol-Preserving
# Context Trimming"): a kept window that BEGINS with a harness message — an
# observation, a batch report, a plan acknowledgement — shows the model the RESULT
# of a call whose request was summarized away. Measured on the live store: 43 of 52
# sessions over `keep_recent` would split exactly there. Moving the window's start
# back by up to `BOUNDARY_MAX` messages keeps the request that produced the result;
# the tokens it costs are bounded and the alternative is a broken call/result pair.
BOUNDARY_MAX = 3


def _is_harness_msg(msg):
    c = msg.get("content") if isinstance(msg, dict) else ""
    return isinstance(c, str) and c.lstrip().startswith("[harness]")


def _trim_boundary(old, recent, limit=BOUNDARY_MAX):
    """Move the split BACK so the kept window never starts with a `[harness]` msg.

    Mutates `old`/`recent`; returns how many messages moved (0 = already safe).
    The message before a harness result is the assistant turn that REQUESTED it, so
    the window grows by pulling the last summarized message forward — one step
    usually restores the call/result pair. Bounded by `limit` and by `old` running
    out; the over-budget guard later drops a leading harness run rather than expose
    it, so the invariant survives a budget squeeze too.
    """
    moved = 0
    # A carried SUMMARY block is never pulled into the verbatim window: it is the
    # summary itself, not a request, and moving it forward left the harness result
    # first anyway with nothing summarized (A54's r87 case: summary-first session,
    # boundary_shift 1, window still on the result). The drop below handles that
    # case instead.
    while (old and recent and moved < limit and _is_harness_msg(recent[0])
           and not _is_summary_block(old[-1])):
        recent.insert(0, old.pop())
        moved += 1
    return moved


def _drop_leading_harness(recent):
    """Drop a leading run of `[harness]` messages (result with no request).

    The complement of `_trim_boundary`: when the bound is reached and the window
    still opens on a result, that result has no visible cause — it is worse than
    tokens saved. Keeps at least one message. Returns how many were dropped.
    """
    n = 0
    while len(recent) > 1 and _is_harness_msg(recent[0]):
        recent.pop(0)
        n += 1
    return n


def compact(messages, budget_tokens, keep_recent=DEFAULT_KEEP_RECENT, summarizer=None,
            force=False, manifest=None):
    """Compact a transcript under a token budget.

    Returns (msgs, stats). Keeps the newest `keep_recent` messages verbatim;
    older ones are merged into one summary message. If even that is over budget,
    more of the "kept" window is summarized (never silently dropped).

    JAG-103: when `summarizer(old_messages) -> str|None` is given, the older turns
    are summarized BY THE MODEL (a faithful prose summary) instead of the local
    extractive merge. A None/empty return (router down, timeout) falls back to
    the extractive path, so compaction can never stall a turn.

    JAG-110: `force=True` skips the "already under budget" early return, so the
    MANUAL "compact now" action always merges the older turns even on a short
    transcript (previously it silently did nothing and never touched the model).

    JAG-214: when the whole transcript is `keep_recent` messages or fewer (e.g. a
    single huge paste), the verbatim window used to swallow EVERYTHING: `old` was
    empty, so (a) the LLM summarizer was never called (manual "compact" looked
    instant and did nothing) and (b) the over-budget shrink DROPPED turns from the
    front — silent data loss. Now we always leave at least the last message
    verbatim and SUMMARIZE the rest, and a retained turn that alone exceeds the
    budget is TRUNCATED (kept with a head) rather than dropped.
    """
    stats = {"input_messages": len(messages),
             "input_tokens": _msgs_tokens(messages),
             "compacted": 0, "kept": 0, "dropped": 0, "truncated": 0, "summary": None,
             "boundary_shift": 0}
    if not messages:
        return [], stats
    if not force and stats["input_tokens"] <= budget_tokens:
        stats["kept"] = len(messages)
        return list(messages), stats
    # Never keep the WHOLE transcript verbatim when we must shrink: leave at least
    # one message to summarize (the newest stays verbatim when there is room).
    if len(messages) > keep_recent:
        keep = keep_recent
    else:
        keep = max(0, len(messages) - 1)
    old = list(messages[:len(messages) - keep])
    recent = list(messages[len(messages) - keep:])
    # If the verbatim window ALONE is over budget, summarize more of it (never
    # drop it): move the oldest "recent" turns into the summarized set.
    while len(recent) > 1 and _msgs_tokens(recent) > budget_tokens:
        old.append(recent.pop(0))
    # Round 87: the verbatim window must not begin with a RESULT whose request is
    # summarized away. Done BEFORE the summary is built, so the call it pulls
    # forward is KEPT (not summarized); the over-budget guard below drops a leading
    # harness run rather than expose it.
    stats["boundary_shift"] = _trim_boundary(old, recent)
    stats["dropped"] += _drop_leading_harness(recent)
    if old:
        # M7: split the window — a previous summary block is carried forward
        # untouched, ONLY the fresh turns go to the summarizer. No fresh turns
        # means no model call: the previous block is returned byte-identical
        # (content cooldown, fully deterministic).
        prev_bodies = [_summary_body(m.get("content") or "")
                       for m in old if _is_summary_block(m)]
        # Heal legacy blocks: a summary persisted before the scratchpad strip
        # existed still carries its <analysis> block; drop it on the way
        # forward (a no-op, byte-identical, for clean blocks).
        prev_bodies = [strip_analysis_scratchpad(b) for b in prev_bodies
                       if b is not None]
        fresh = [m for m in old if not _is_summary_block(m)]
        if prev_bodies and not any(_is_effective_turn(m) for m in fresh):
            _carried = old[next(i for i, m in enumerate(old)
                                if _is_summary_block(m))].get("content")
            _cbody = _summary_body(_carried or "")
            _chealed = strip_analysis_scratchpad(_cbody) \
                if _cbody is not None else None
            if _chealed is not None and _chealed != _cbody:
                _cprefix = (EXTRACTIVE_PREFIX
                            if (_carried or "").startswith(EXTRACTIVE_PREFIX)
                            else SUMMARY_PREFIX)
                summary = _cprefix + _chealed
            else:
                summary = _carried
            stats["summary"] = "carried"
            stats["summary_carried"] = True
        else:
            stats["summary_carried"] = False
            new_body = None
            new_from_llm = False
            if summarizer is not None and any(_is_effective_turn(m) for m in fresh):
                try:
                    raw = summarizer(fresh)
                except Exception:  # noqa: BLE001 — fall back to the local merge
                    raw = None
                if raw:
                    raw = str(raw)
                    stripped = _summary_body(raw)
                    new_body = stripped if stripped is not None else raw
                    new_body = strip_analysis_scratchpad(new_body)
                    new_from_llm = True
            if new_body is None:
                # Extractive fallback on the FRESH turns only (legacy path: no
                # previous summary to carry, keep the legacy prefix verbatim).
                summary_lines = []
                for m in fresh:
                    role = m.get("role", "?")
                    # JAG-238: content may be a non-str (see count_tokens).
                    content = m.get("content") or ""
                    if not isinstance(content, str):
                        content = str(content)
                    content = content.strip().replace("\n", " ")
                    # JAG-461: never fold harness scaffolding into the user-facing summary
                    # block — a raw "[harness] Observation for tool …" dump is noise, not
                    # memory (that was the "junk repeated in context" the operator saw when
                    # the LLM summarizer was unavailable). A previous system summary is
                    # skipped too, so summaries never nest.
                    if role == "system" or content.startswith("[harness]"):
                        continue
                    if content:
                        summary_lines.append("%s: %s" % (role, content[:160]))
                extractive_body = "\n".join(summary_lines[-40:])
                if prev_bodies:
                    new_body = extractive_body
                    new_from_llm = False
                else:
                    summary = EXTRACTIVE_PREFIX + extractive_body
                    stats["summary"] = "extractive"
                    new_body = None  # legacy path already stored; skip combine
            if new_body is not None:
                if prev_bodies:
                    combined = "\n".join([b for b in prev_bodies if b] +
                                         ([new_body] if new_body else []))
                    _cap = combined_summary_cap()
                    if len(combined) > _cap:
                        combined = combined[-_cap:]
                    summary = SUMMARY_PREFIX + combined
                else:
                    summary = SUMMARY_PREFIX + new_body
                stats["summary"] = "llm" if new_from_llm else "extractive"
        # F6: append the mechanical anchors AFTER the body is final (and after the
        # COMBINED cap pruned it), so the details a long task needs to continue
        # survive the LLM and extractive paths. `exclude=summary` stops a second
        # compaction from repeating what the carried body already lists.
        # 2026-11-14 (bug hunt, context axis): NOT on the carried path — that branch
        # is taken only when NOTHING in `fresh` is an effective turn, so every item
        # the miner could find there is `[harness]` scaffolding (exactly what
        # JAG-461 keeps out of this summary as noise), and appending it broke the
        # documented "previous block returned byte-identical" cooldown.
        if isinstance(summary, str) and not stats["summary_carried"]:
            _anchors = anchors_block(fresh, exclude=summary)
            if _anchors:
                summary = summary.rstrip() + "\n\n" + _anchors
                stats["anchors"] = len(_anchors)
            # Folio L2: the runtime record of the calls these turns made. Appended
            # AFTER the anchors so a failure is never the section a cap prunes.
            _cut = None
            try:
                _ts = [float(m.get("ts") or 0) for m in fresh
                       if isinstance(m, dict) and m.get("ts") is not None]
                _cut = max(_ts) if _ts else None
            except (TypeError, ValueError):
                _cut = None
            _man = manifest_block(manifest, until=_cut, exclude=summary)
            if _man:
                summary = summary.rstrip() + "\n\n" + _man
                stats["manifest"] = len(_man)
        stats["compacted"] = len(old)
        msgs = [{"role": "system", "content": summary}]
    else:
        msgs = []
    for m in recent:
        msgs.append(m)
        stats["kept"] += 1
    # 2026-12-13 (operator: "the remaining messages not respected"): the verbatim
    # window is a CONTRACT, not a hint — the newest `keep_recent` messages must
    # survive. When the summary block alone pushes the output over budget, SHRINK
    # THE SUMMARY to make room; never drop the verbatim window below. Measured on
    # session `architect`: keep_recent=5, 12 messages, a summary larger than the
    # room collapsed the transcript to ONE message (dropped=5, kept=0) while the
    # marker still claimed the newest 5 were kept. The summary is the lossy part;
    # the recent turns are the working set the next turn must still see.
    #
    # Two guards keep this from breaking the established contracts:
    #  * only when the budget can hold the window AND a usable summary — a budget
    #    smaller than that cannot keep the window anyway, and there the summary
    #    (with its anchors) is what must survive (tests D / 4);
    #  * the TAIL is kept, not the head: the combined cap prunes from the
    #    front and `anchors_block` is appended LAST, so the anchors/manifest (and
    #    the newest sections) are the tail by design (tests D / 4b). The leading
    #    SUMMARY_PREFIX is preserved so the block is still recognised as a summary.
    if old and msgs and _msgs_tokens(msgs) > budget_tokens:
        _fixed = _msgs_tokens(recent)
        if budget_tokens >= _fixed + _MIN_SUMMARY_TOKENS:
            keep_chars = (budget_tokens - _fixed) * 4
            _body = msgs[0].get("content")
            if isinstance(_body, str) and len(_body) > keep_chars + len(_TRIM_NOTE):
                _head = ""
                for _p in _SUMMARY_PREFIXES:
                    if _body.startswith(_p):
                        _head, _body = _p, _body[len(_p):]
                        break
                msgs[0] = dict(msgs[0], content=_head + _TRIM_NOTE + _body[-keep_chars:].lstrip())
                stats["summary_shortened"] = True
    out_tokens = _msgs_tokens(msgs)
    # JAG-214: a retained turn that ALONE exceeds the budget is truncated (kept
    # with a head) rather than dropped — losing a turn is worse than shortening it.
    marker = " …[truncated]"
    guard = 0
    while recent and out_tokens > budget_tokens and guard < 4096:
        guard += 1
        head = dict(recent[0])
        rest = _msgs_tokens(([{"role": "system", "content": msgs[0]["content"]}] if old else [])
                            + recent[1:])
        room_chars = max(0, (budget_tokens - rest) * 4)
        content = str(head.get("content", ""))
        if room_chars >= 80 and len(content) > room_chars:
            head["content"] = content[:max(0, room_chars - len(marker))] + marker
            recent[0] = head
            stats["truncated"] += 1
        else:
            recent.pop(0)          # nothing sensible to keep of it
            stats["dropped"] += 1
            stats["kept"] -= 1
            # Round 87: a harness message whose request was just dropped is a
            # result with no call — drop the leading run too, or the window would
            # begin with an answer to a question the model cannot see.
            while len(recent) > 1 and _is_harness_msg(recent[0]):
                recent.pop(0)
                stats["dropped"] += 1
                stats["kept"] -= 1
        msgs = ([{"role": "system", "content": msgs[0]["content"]}] if old else []) + recent
        out_tokens = _msgs_tokens(msgs)
    stats["output_tokens"] = out_tokens
    return msgs, stats


class MemoryStore:
    """The ONE store facade Context Assembly goes through (search + upsert).

    A thin named owner over `memory.search` (which routes semantic queries to
    `memory.semantic_query` over the in-memory vector index) and
    `memory.store`. It adds no
    behaviour: every method forwards, so existing callers of the memory
    module keep theirs. Retrieval code names THIS, not the store internals.
    """

    @staticmethod
    def search(query_text, kind=None, limit=10, semantic=False, workspace=None,
               predicate=None):
        """Forward to `memory.search` (predicate filters before ranking).

        With no predicate the call keeps its EXACT pre-facade shape (five
        positional args) — callers/tests that stub `memory.search` with that
        signature must keep working untouched.
        """
        from longrun.memory import memory
        if predicate is None:
            return memory.search(query_text, kind, limit, semantic, workspace)
        return memory.search(query_text, kind, limit, semantic, workspace,
                             predicate=predicate)

    @staticmethod
    def upsert(kind, content, **meta):
        """Forward to `memory.store` (append-only write, returns the record)."""
        from longrun.memory import memory
        return memory.store(kind, content, **meta)


def _hit(score, rec):
    """The retrieve hit shape for one record.

    A record whose source file exists also carries its `mtime`, and `stale`
    says whether that file moved on after the record was written
    (mtime > ts + 1e-6, the codeindex freshness comparison). No source file ->
    the pre-existing shape, untouched. A non-numeric stored `mtime` (freeform
    meta is stringified on write) is treated as None for the comparison:
    `stale=False`, never a TypeError — retrieve()'s blanket except would
    otherwise turn one bad record into a silent [] for the whole query.
    """
    hit = {"score": round(score, 3), "kind": rec.get("kind"), "mid": rec.get("mid"),
           "ts": rec.get("ts"), "content": (rec.get("content") or "")[:300]}
    raw_mtime = rec.get("mtime")
    if raw_mtime is not None:
        hit["mtime"] = raw_mtime
        try:
            mtime = float(raw_mtime)
        except (TypeError, ValueError):
            mtime = None
        try:
            ts = float(rec.get("ts"))
        except (TypeError, ValueError):
            ts = None
        hit["stale"] = bool(mtime is not None and ts is not None
                            and mtime > ts + 1e-6)
    return hit


def retrieve(query_text, top_k=RETRIEVAL_TOP_K, semantic=True, workspace=None,
             predicate=None):
    """Pull relevant memories for context injection (score >= 0.15).

    M1: `workspace` keeps a lesson learned in one project out of the prompt of
    another. `None` injects every record, i.e. the pre-M1 behaviour.
    `predicate` (callable on the record dict) is an extra metadata filter the
    store applies BEFORE ranking/rerank; `None` changes nothing.
    """
    try:
        if not query_text:
            return []
        hits = MemoryStore.search(query_text, None, top_k, semantic, workspace,
                                  predicate=predicate)
        out = [_hit(s, r) for s, r in hits]
        # The vector index is rebuilt periodically; records written since the
        # last rebuild are invisible to it, so merge a keyword pass too.
        if semantic:
            seen = {(h["kind"], h["ts"]) for h in out}
            for s, r in MemoryStore.search(query_text, None, top_k, False,
                                           workspace, predicate=predicate):
                key = (r.get("kind"), r.get("ts"))
                if key not in seen:
                    out.append(_hit(s, r))
        out.sort(key=lambda h: h["score"], reverse=True)
        out = out[:max(top_k * 3, top_k)]   # a candidate pool for the re-ranker
        # SECOND STAGE: the same cross-encoder the knowledge base uses (one
        # implementation). Recall here is not use, and rank fusion cannot tell a
        # memory that answers the turn from one that merely shares words — so the
        # best `top_k` are chosen by reading them against the query. Fail-open:
        # disabled, unreachable or slow leaves the fused order untouched.
        from longrun.model import rerank as _rerank
        got = _rerank.apply(query_text, out,
                            text_of=lambda h: h.get("content") or "",
                            top_n=top_k)
        items = got["items"]
        # MEMOIR-lite (2d4722004007): the reply's use of an injected memory is already
        # measured at the end of every turn (`usage_signal`, published as
        # `memory.use`); until now nothing consumed it. A bounded multiplier now
        # lets a memory that keeps HELPING outrank one that only shares words,
        # and lets one that is retrieved but never used decay. Fail-open: the
        # relevance order stands when the ledger is missing or unreadable.
        try:
            from longrun.memory import attribution as _attr
            items = _attr.rerank(items)
        except Exception:  # noqa: BLE001 — ranking must never break a turn
            pass
        return items[:top_k]
    except Exception:
        return []


# Words too common to be evidence that a memory was USED — `min_overlap` counted
# them, so a memory made of generic words matched any reply (found in independent
# review 2026-11-05).
_STOPWORDS = frozenset(
    "this that with from your have will what when then they them their there here into "
    "over under about after before should could would must need want also more most less "
    "than very just only same some such make made does done been being".split())


def _norm_words(text):
    """Lowercased alphanumeric words of length >= 4 that are not generic filler."""
    return {w for w in re.sub(r"[^a-z0-9 ]+", " ", str(text or "").lower()).split()
            if len(w) >= 4 and w not in _STOPWORDS}


def usage_signal(reply, memories, min_overlap=0.6):
    """Which injected memories the reply actually USED (B-6 / 8aa7b92ea3b5).

    A memory counts as used when the reply repeats enough of its distinctive
    words (>= `min_overlap` of them) — a heuristic, labelled as one, because the
    point is to HAVE a signal at all, not to prove attribution. Recall is not use:
    the strongest memory system recalled 0.621 vs full context's 0.570 yet used
    0.247 vs 0.431 (2026-11-05), so a count of hits says nothing about the answer.
    """
    rt = _norm_words(reply)
    injected, used = 0, []
    for m in memories or []:
        mid = (m or {}).get("mid")
        if not mid:
            continue
        injected += 1
        ct = _norm_words(m.get("content"))
        if len(ct) >= 3 and rt and (len(ct & rt) / float(len(ct))) >= min_overlap:
            used.append(mid)
    return {"injected": injected, "used": len(used), "unused": injected - len(used),
            "used_ids": used}


def wire_content(msg):
    """The text this stored message actually carried when it was SENT (2026-11-10).

    The chat turn is sent AUGMENTED — the user text plus the memory index, the live
    task list and the retrieved memories — and stored RAW (the operator's own words,
    which is what the chat shows). Rebuilding the next turn from the raw text made
    the history differ from what the provider had already processed, so the prefix
    cache missed and the WHOLE transcript was re-prefilled every turn (measured:
    first call of a turn 100% uncached, vs 2.2% for the calls after it inside the
    same turn). `agent.assemble_turn` records the sent text on the stored message as
    `wire`, and every reader that needs the TRANSCRIPT uses this ONE accessor.

    No `wire` (old session, or a turn that never finished) → the raw content, i.e.
    exactly the previous behaviour.
    """
    if not isinstance(msg, dict):
        return msg
    wire = msg.get("wire")
    if isinstance(wire, str) and wire:
        return wire
    return msg.get("content")


def build(system_prompt, messages, message=None, budget_tokens=DEFAULT_BUDGET,
          keep_recent=DEFAULT_KEEP_RECENT, retrieve_memory=True, workspace=None,
          manifest=None, query=None):
    """Full pipeline: compaction + retrieval. Returns (msgs, stats).

    Context Assembly one-home: `agent.assemble_turn` is the SINGLE owner of
    turn context assembly; this function is its internal pipeline (plus the
    deliberate meter path in `core/httpapi.context_usage`, which calls it
    with `retrieve_memory=False`). Do not assemble a turn anywhere else.

    `msgs` is ready to send: [system(s)...] + compacted transcript + [user message].
    `manifest` is the session's tool-card list (Folio L2); only `compact` reads it.

    `query` (2026-12-23): the text retrieval ranks memories against; it defaults
    to `message`. `assemble_turn` passes the user's OWN request, because it builds
    the SENT message by appending per-turn blocks (matched skills, the memory
    index, the live task list, the meter) — ranking memories against that
    augmented text is circular (the selected index re-enters the query) and noisy.
    """
    query = query if query is not None else (
        message or (messages[-1].get("content") if messages else ""))
    stats = {"budget_tokens": budget_tokens, "keep_recent": keep_recent,
             "retrieval_query": (query or "")[:120]}
    # JAG-99: the system prompt is sent uncompacted and dominates small budgets;
    # compact the transcript against what is LEFT for it, so the TOTAL prompt
    # (system + transcript) stays within `budget_tokens`.
    room = max(1024, budget_tokens - count_tokens(system_prompt))
    msgs, cstats = compact(messages, room, keep_recent, manifest=manifest)
    stats.update({"compaction": cstats})
    if retrieve_memory and query:
        hits = retrieve(query, workspace=workspace)
        stats["retrieved_memories"] = len(hits)
        # B-6 (8aa7b92ea3b5): record WHICH memories went in, so a turn can later say which
        # of them were used. Recall is not use: the strongest memory system beats
        # full context on recall (0.621 vs 0.570) and trails badly on use (0.247
        # vs 0.431), with 21-27% of recalled memories going unused (2026-11-05).
        stats["memory_ids"] = [h.get("mid") for h in hits if h.get("mid")]
        stats["memories"] = [{"mid": h.get("mid"), "kind": h.get("kind"),
                              "score": h.get("score"),
                              "relevance": h.get("relevance"),
                              "content": h.get("content")}
                             for h in hits if h.get("mid")]
        # "I see what is real": when the cross-encoder reordered the memories, say
        # so and name the model — otherwise the injected order looks like fusion.
        _rr_hits = [h for h in hits if h.get("relevance") is not None]
        stats["rerank"] = {"applied": bool(_rr_hits),
                           "count": len(_rr_hits)}
        if _rr_hits:
            try:
                from longrun.model import rerank as _rr_mod
                stats["rerank"]["model"] = _rr_mod.cfg().get("model")
            except Exception:  # noqa: BLE001 — stats must never break a prompt
                pass
        if hits:
            mem_block = "Relevant memories from previous sessions:\n" + "\n".join(
                # Show the score that actually ordered the list: the cross-encoder
                # relevance when it ran, the retrieval score otherwise.
                "- (%s, score %.2f) %s"
                % (h["kind"], h.get("relevance", h["score"]), h["content"])
                for h in hits)
            # 2026-11-10 (prefix cache): this block changes with the QUERY, so as a
            # SYSTEM message between the prompt and the transcript it invalidated the
            # whole transcript prefix on every turn. It now rides the LAST user turn,
            # with the memory index and the live task list (`user_turn_context`) —
            # volatile text goes last, never in the middle of the stable prefix.
            if message:
                message = str(message) + "\n\n" + mem_block
            else:
                msgs = [{"role": "system", "content": mem_block}] + msgs
    msgs = [{"role": "system", "content": system_prompt}] + msgs
    if message:
        msgs.append({"role": "user", "content": message})
    stats["final_messages"] = len(msgs)
    stats["final_tokens"] = _msgs_tokens(msgs)
    return msgs, stats


def preview(session, message=None, budget_tokens=DEFAULT_BUDGET, keep_recent=DEFAULT_KEEP_RECENT):
    """Dry-run against a harness session dict (no LLM call). Evidence-shaped."""
    from longrun.core import server  # lazy: server imports this module's consumers, not us
    sess = server.load_session(session) if session else None
    if not sess:
        return {"error": "session not found: %s" % session}
    # JAG-366: use the REAL section-registry prompt (what `assemble_turn` sends),
    # not the legacy monolithic constant — otherwise the budget/compaction maths
    # ran against a ~64-token prompt and the preview LIED about what would be sent.
    try:
        sysp = server.chat_system_prompt(sess)
    except Exception:  # noqa: BLE001 — a dry-run must never raise
        sysp = server.SYSTEM_PROMPT
    # SL-6: the dry-run must measure the SAME text `assemble_turn` sends — a
    # `/<skill>` token injects its SKILL.md into the real turn, so measuring the
    # raw token made the preview report a prompt that is never sent.
    eff_message = message
    if message:
        try:
            from longrun.agent.agent import apply_skill_slash
            eff_message = apply_skill_slash(message)
        except Exception:  # noqa: BLE001 — a dry-run must never raise
            eff_message = message
    _hist = [dict(m, content=wire_content(m)) if isinstance(m, dict) else m
             for m in sess.get("messages", [])]
    msgs, stats = build(sysp, _hist, eff_message,
                        budget_tokens, keep_recent, retrieve_memory=False,
                        manifest=sess.get("tool_cards"))
    stats["system_prompt_tokens"] = count_tokens(sysp)
    # retrieval is reported separately so the check can observe memory hits
    hits = retrieve(message or (sess["messages"][-1]["content"] if sess["messages"] else ""),
                    workspace=sess.get("workspace"))
    stats["retrieval_hits"] = len(hits)
    stats["retrieval_ids"] = [h.get("mid") for h in hits if h.get("mid")]
    stats["retrieval_samples"] = [h["content"][:120] for h in hits[:3]]
    stats["rerank_applied"] = sum(1 for h in hits if h.get("relevance") is not None)
    stats["session_id"] = sess["id"]
    stats["transcript_messages"] = len(sess.get("messages", []))
    return stats
