"""Prose-tolerant text helpers: split `<think>` blocks, recover JSON from prose.

Models frequently wrap their action JSON in prose and emit SEVERAL values in one
message; these scanners recover each complete value without dropping the turn.

Extracted from ``server.py`` (JAG-370). Pure functions, stdlib only.
"""
import json
import re


#: Every reasoning-wrapper a model has been seen to emit. The LITERAL `<think>` was
#: the only one matched before 2026-11-01, so `<think signature="reasoning-details://…">`
#: — what the routed model actually sends — went straight through to the answer surface
#: (measured on GAIA: the graded answer became the whole thinking block).
_THINK_BLOCK = re.compile(
    r"<(think|thinking|reasoning|analysis|thought)(?:\s[^>]*)?>(.*?)</\1\s*>",
    re.S | re.I)
#: An opening tag that was never closed. Dropping only the tag keeps whatever text
#: follows, which is the honest choice: the reasoning and the answer are then
#: indistinguishable, and cutting at the tag would throw the answer away.
_THINK_OPEN = re.compile(r"<(think|thinking|reasoning|analysis|thought)(?:\s[^>]*)?>", re.I)


def action_args(value):
    """The model's `args` as a mapping — a malformed shape becomes {} (never raises).

    2026-12-08 (session `architect`, twice): the model emitted `"args": ["…"]` and
    `dict(act["args"])` raised `ValueError: dictionary update sequence element #0
    has length 1; 2 is required`, which killed a turn of 52 rounds and was then
    reported as "The model request failed … review its provider settings" — a
    MALFORMED CALL is not a transport failure. Handing back `{}` reaches the tool
    gate as missing arguments, so the model gets the ordinary "required argument"
    nudge and the turn continues.

    A dict passes through; a JSON OBJECT string (weak models emit the blob as a
    string) is decoded; a list contributes only its real `(k, v)` pairs; anything
    else is `{}` — never an exception, never a guess at the caller's intent.
    """
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    if isinstance(value, (list, tuple)):
        out = {}
        for item in value:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                out[str(item[0])] = item[1]
        return out
    return {}


def strip_think(text):
    """Split every `<think …>…</think>` block out of content.

    Tolerates attributes (`<think signature="…">`), any case, the
    `thinking`/`reasoning`/`analysis`/`thought` spellings, and SEVERAL blocks. An
    unclosed opening tag is dropped as a token (the body is kept), because a turn
    that never closed the block still has to answer.
    """
    if not text or "<" not in text:
        return text, None
    found = []

    def _take(m):
        found.append(m.group(2))
        return ""

    clean = _THINK_BLOCK.sub(_take, text)
    if not found:
        return _THINK_OPEN.sub("", text), None
    clean = _THINK_OPEN.sub("", clean)
    return clean, "\n\n".join(found).strip() or None


#: JSON string escapes for the control characters a model writes RAW (a literal
#: newline/tab instead of `\n`), which makes an otherwise-valid object unparseable.
_JSON_CTRL_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}


def _escape_control_chars(blob):
    """Escape RAW control characters that sit INSIDE JSON string literals.

    A model that writes a multi-line value emits technically-INVALID JSON —
    `"code": "line1<newline>line2"` with a REAL newline — so `json.loads` rejects
    the whole object ("Invalid control character"). The intent is unambiguous: the
    control character is a literal character of the string, so escape it (and only
    inside string literals) and let the parser read the model's call. Measured
    2026-11-21 (session 5033e643711a): `{"action":"tool","tool":"python.run", …}`
    carried raw newlines, so the call never ran and 2 KB of raw JSON was painted in
    the chat as the turn's answer.
    """
    out, in_str, esc = [], False, False
    for ch in blob:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            elif ch in _JSON_CTRL_ESCAPES:
                out.append(_JSON_CTRL_ESCAPES[ch])
                continue
            elif ord(ch) < 0x20:
                out.append("\\u%04x" % ord(ch))
                continue
        elif ch == '"':
            in_str = True
        out.append(ch)
    return "".join(out)


def inline_code_ranges(text):
    """(start, end) of every INLINE code span in `text` (CommonMark backtick runs).

    2026-11-21 (bug hunt, session b7329cccf94c): a verification report wrote
    `POST /api/tools/call {"tool":"fs.read"}` — a QUOTATION inside an inline code
    span. `extract_action_json` read it as the turn's action, the call ran with no
    arguments and failed, and the same sentence in each of the next five reports
    re-fired the "repeat" guard: seven harness rows in one close-out. A call inside
    backticks is prose, never an emission.

    A FENCED block (```…```) is deliberately NOT a span here: models habitually wrap
    a REAL call in ```json, and those must keep running.
    """
    out, i, n = [], 0, len(text or "")
    while i < n:
        if text[i] != "`":
            i += 1
            continue
        j = i
        while j < n and text[j] == "`":
            j += 1
        ticks = j - i
        k = j
        close = None
        while k < n:
            if text[k] != "`":
                k += 1
                continue
            m = k
            while m < n and text[m] == "`":
                m += 1
            if m - k >= ticks:
                close = m
                break
            k = m
        if close is None:      # an unclosed run is literal text, not a span
            i = j
            continue
        if ticks < 3:          # a fence, not an inline span — never masked
            out.append((i, close))
        i = close
    return out


def _single_quote_is_bracket(text, i, closing):
    """Is the `'` at `i` an OPENING quote and the one at `closing` its CLOSING quote?

    A real quotation is bounded by whitespace (` 'a phrase' `); an APOSTROPHE is not
    (`don't`, `agents'`). Without this test, pairing quotes at random would let a
    stray apostrophe pair with another one 1000 chars later and mask a REAL call in
    between — the mask must never hide an emission.
    """
    before = text[i - 1] if i > 0 else " "
    after_open = text[i + 1] if i + 1 < len(text) else ""
    before_close = text[closing - 1] if closing > 0 else ""
    after = text[closing + 1] if closing + 1 < len(text) else " "
    return ((i == 0 or before.isspace() or before in "([{—-")
            and after_open not in ("", " ")
            and before_close not in ("", " ")
            and (after.isspace() or after in ".,;:!?)]}'\"—-"))


def single_quote_ranges(text):
    """(start, end) of every well-formed SINGLE-quoted span in `text`.

    2026-11-21 (round 165, session b7329cccf94c): the model's explicit finish summary
    read *"the exact sentence **'**The harness once executed the quotation
    POST /api/tools/call {"tool":"fs.read"} and it was denied.**'** was quoted…"*. The
    JSON sat inside SINGLE quotes, so `looks_like_json_action` still called the whole
    summary machine text and the harness replaced a real answer with "The turn ended
    before a final answer" — the operator's *"I don't want agents stopping
    unexpectedly"*. Prose quotes a sentence with `'…'`; that is a quotation too.

    Measured before shipping: of 2148 assistant messages in the live store, extending
    the mask to these spans changes the SELECTED action in 2 messages and both are
    phantom picks (a shell `-d '{…}'` argument, a payload dump) — no real emission is
    hidden.
    """
    out, i, n = [], 0, len(text or "")
    while i < n:
        if text[i] != "'":
            i += 1
            continue
        j, close = i + 1, None
        while j < n:
            if text[j] == "'" and _single_quote_is_bracket(text, i, j):
                close = j
                break
            j += 1
        if close is None:      # an apostrophe (or an unclosed quote) is literal text
            i += 1
            continue
        out.append((i, close + 1))
        i = close + 1
    return out


def quotation_ranges(text):
    """Every QUOTED span in `text`: inline code spans + well-formed `'…'` spans.

    The ONE reader both the extractor and the reply judgement use, so a JSON object
    that is quoted in prose can never be an emission in one place and an action in
    another.
    """
    return sorted(inline_code_ranges(text) + single_quote_ranges(text))


def mask_quotations(text):
    """`text` with every QUOTED span's body blanked (same length, offsets kept).

    The ONE helper the machine-text judgement uses: anything inside backticks or
    single quotes is a quotation, so a JSON object there can never be the message's
    action.
    """
    text = text or ""
    spans = quotation_ranges(text)
    if not spans:
        return text
    parts, last = [], 0
    for a, b in spans:
        if a < last:
            continue
        parts.append(text[last:a])
        parts.append(" " * (b - a))
        last = b
    parts.append(text[last:])
    return "".join(parts)


def iter_json_objects(text):
    """Every balanced top-level JSON object/array found in `text`, in order.

    Models frequently wrap their action JSON in prose ("Here is the plan. {..} Now
    I proceed. {..}") or emit SEVERAL actions in one message. The old
    first-`{`..last-`}` slice swallowed the prose between the objects and failed
    to parse, so the turn fell through to "announce and stop". This scanner walks
    the text with a brace/quote-aware cursor and yields each complete value
    independently.
    """
    return [obj for _start, _end, obj in _iter_json_spans(text)]


def _scan_json_value(text, i):
    """`(end_offset, value)` of the balanced JSON value starting at `text[i]`.

    `(None, None)` when the value never closes (a truncated call). End offsets are
    what tells a real action apart from a quoted example: the action is the
    message's CONCLUSION, so only a value that ENDS the message may be executed.
    """
    n, depth, instr, esc, j = len(text), 0, False, False, i
    while j < n:
        c = text[j]
        if instr:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                instr = False
        else:
            if c == '"':
                instr = True
            elif c in "{[":
                depth += 1
            elif c in "}]":
                depth -= 1
                if depth == 0:
                    blob = text[i:j + 1]
                    try:
                        return j + 1, json.loads(blob)
                    except Exception:  # noqa: BLE001
                        # A model's multi-line string value makes the object invalid
                        # for the strict parser (raw control chars): escape them and
                        # retry before dropping the model's call on the floor.
                        try:
                            return j + 1, json.loads(_escape_control_chars(blob))
                        except Exception:  # noqa: BLE001 — unparseable blob
                            return j + 1, None
        j += 1
    return None, None


def _iter_json_spans(text):
    """`(start, end, value)` for every balanced top-level JSON value in `text`."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text[i] in "{[":
            end, val = _scan_json_value(text, i)
            if end is not None:
                if val is not None:
                    out.append((i, end, val))
                i = end
                continue
        i += 1
    return out


#: What may follow a JSON value that still counts as the message's CONCLUSION:
#: whitespace, a closing ``` fence, a closing `<json>` tag, or closing punctuation.
#: Anything else is prose.
#:
#: 2026-11-27 (session architect): the model wrapped its action as
#: `<json>\n{"action":"tool",…}\n</json>`. The `</json>` footer is not in
#: `_TAIL_ONLY`, so `tail_json_spans` saw no call, `extract_action_json` returned
#: None and the harness persisted/streamed the raw envelope as the turn's final
#: answer (three todo.update calls were swallowed the same way, so the harness
#: kept rejecting an answer it thought had never closed its steps).
#:
#: 2026-12-01 (session architect, again): the SAME drift one glyph further — the
#: model emitted the closing tag TWICE (`…}\n</json>\n</json>`), and a single
#: optional `</json>` could not consume the second one, so `_TAIL_ONLY` failed and
#: the action was invisible again: the final `agent.get` was never executed and the
#: turn stopped on a bare harness note. The footer is therefore REPEATED (`*`).
#:
#: 2026-12-01 (session 5033e643711a, "Master"): the model drifted the wrapper NAME
#: itself — `<action>{"action":"todo.write",…}</action>`. Only `</json>` was accepted,
#: so the `</action>` footer hid the call exactly as the doubled `</json>` had: the
#: parser found no action AND the classifier called the envelope prose, so it was
#: shipped as the model's ANSWER and the turn stopped. The closing tag of ANY single
#: wrapper is machine noise — accept `</name>` whatever the model names it, so the
#: object INSIDE is judged as the message's conclusion.
#:
#: 2026-12-02 (session b7329cccf94c, A54): the model closed the object with ONE brace
#: TOO MANY (`…,"end_line":270}}]}}` — balance −1), and a stray `<` preceded it
#: (`<{"action":"batch",…}`). The balanced object no longer ENDED the message (a `}`
#: followed), so `tail_json_spans` dropped it, `extract_action_json` returned None and
#: the raw call was painted in the chat. A trailing run of STRAY closers is not prose:
#: accept `}`/`]` after the value, the same way punctuation is accepted.
#:
#: 2026-12-05 (session architect): the drift COMBINED — a `<json>` wrapper AND the stray
#: trailing brace, the brace BEFORE the footer (`…]}}\n</json>`). The tail grammar was
#: ORDERED (closing tags, then punctuation), so `</json>}` matched but `}</json>` did
#: not: the call went invisible and the turn spent THREE rounds re-emitting it. The tail
#: items (closing tag / fence / stray closer+punctuation) are now accepted in ANY order
#: and repetition.
#:
#: 2026-12-05 (review of aeefcb79): the ORDER-ANY alternation above is a nested
#: quantifier — `(?:A|B|C\s*)*` — and it was proven measurably slower than the ordered
#: form it replaced (0.001 ms -> 3.7 ms on a 20 000-closer tail) because the `\s*`
#: inside the star makes whitespace boundaries ambiguous. Worse, the same `[.,;:!?}\]]`
#: run it inherited from v-earlier was UNBOUNDED, so a long punctuation tail was
#: already classified as machine noise. The tail is a tiny GRAMMAR, not a regex
#: problem: it is now a single forward scan (O(n), no backtracking, no ambiguity),
#: it tolerates a closing fence WITH an info string (` ```text `, ` ```json `) that
#: the bare-fence branch always rejected, and it REFUSES a run longer than
#: `_TAIL_MAX_ITEMS` — a drift is one to three items, so a longer run is text.
_TAIL_TAG = re.compile(r"</\s*[A-Za-z_][\w.:-]*\s*>")
#: ` ``` ` or ` ```text ` — a closing fence carries an optional info string; the
#: length cap keeps the scan from swallowing prose that merely starts with a fence.
_TAIL_FENCE = re.compile(r"```[^\n`]{0,32}")
#: The lone characters a model leaves behind after its value: closing punctuation
#: and the stray closers of a balance drift. Whitespace between them is allowed.
_TAIL_JUNK = re.compile(r"[.,;:!?}\]]")
#: 2026-12-16 (session c3481bce7b5c, msg 35): the model writes the call object
#: and then a DRIFTED key INSIDE what it thinks is the envelope —
#: `{"action":"tool","tool":"python.run","args":{…}}, "_native": true}` — i.e.
#: `, "key": <scalar>` followed by the stray closer. `_TAIL_JUNK` accepts the brace
#: but not the key, so the classifier called the message PROSE: the call never ran
#: and the post-turn verifier judged a tool-call message as the turn's FINAL answer
#: (measuring 497 of 541 assistant messages carrying the `_native` marker).
#:
#: ONLY the harness's OWN envelope markers are accepted as a drifted key. A generic
#: `, "key": value` tail would make a report that quotes a call (`… {"action":…},
#: "note": "x"`) executable — the ghost-execution failure this grammar exists to
#: prevent (2026-11-22, session 4dc73d4ef973).
_TAIL_KEYS = r'(?:_native|_harness|thought|note)'
_TAIL_KV = re.compile(r',\s*"' + _TAIL_KEYS + r'"\s*:\s*'
                      r'(?:true|false|null|-?\d+(?:\.\d+)?|"[^"\n]*")')
#: A real drift is 1-3 items (a doubled `</json>`, one brace too many, a fence).
#: Beyond this the "tail" is no longer an envelope: it is prose, and it must not be
#: silently discarded to make a quoted object executable.
_TAIL_MAX_ITEMS = 64


def _is_machine_tail(tail):
    """True when `tail` is ONLY the noise a model leaves after its JSON value.

    A forward scan, item by item — closing tag, closing fence (info string allowed),
    or one stray closer/punctuation — in ANY order and repetition, with whitespace
    skipped and an item cap. Never called on text that had no decoded value before
    it: `tail_json_spans` asks this question ONLY about `text[end:]`, where `end` is
    the offset of a value that `_scan_json_value` already decoded, so "accept the
    tail" can never promote a message that carried no value at all.
    """
    i, n, items = 0, len(tail), 0
    while i < n:
        c = tail[i]
        if c.isspace():
            i += 1
            continue
        items += 1
        if items > _TAIL_MAX_ITEMS:
            return False
        if c == ",":
            m = _TAIL_KV.match(tail, i)
            if m:
                i = m.end()
                continue
        if c == "<":
            m = _TAIL_TAG.match(tail, i)
            if not m:
                return False
            i = m.end()
            continue
        if c == "`":
            m = _TAIL_FENCE.match(tail, i)
            if not m:
                return False
            i = m.end()
            continue
        if _TAIL_JUNK.match(tail, i):
            i += 1
            continue
        return False
    return True


def tail_json_spans(text):
    """`(start, end, value)` for balanced JSON values that END the message."""
    return [(s, e, v) for s, e, v in _iter_json_spans(text) if _is_machine_tail(text[e:])]


def json_value_end(text, start):
    """End offset of the balanced JSON value at `start`; None when it never closes.

    Used by the reply judgement: a call cut off mid-emission (no closing brace) is
    still a call attempt; a COMPLETE object quoted mid-sentence is a report.
    """
    return _scan_json_value(str(text or ""), int(start))[0]


#: The keys that make a JSON object an ACTION rather than a data artifact.
_ACTION_KEYS = ("action", "tool", "tool_name", "todos", "steps", "calls", "tool_calls")


def extract_action_json(text):
    """The JSON object the model MEANT as its action: the LAST action-shaped one.

    Measured 2026-11-01 (GAIA `5d0080cb`): the model's prose/scratchpad QUOTED an
    earlier action ("… not {"tool":"todo.update"} …") before the real action at the
    end of the message. `extract_json` returns the FIRST object, so the harness
    rejected a call the model had not made — and the model, seeing its correct JSON
    refused, re-emitted the identical thing four times. An action is the message's
    CONCLUSION, not the first JSON that happens to appear in it.

    2026-11-21: the same hazard with NO later action — a report that QUOTES a call
    inside inline backticks (`` `POST /api/tools/call {"tool":"fs.read"}` ``) had the
    quotation executed as the turn's action, then re-blocked on every retry. A JSON
    value that starts inside a QUOTED span (backticks, or a well-formed `'…'`) is prose
    and is never an action; a fenced block still counts (models wrap real calls in
    ```json).

    2026-11-22 (live session 4dc73d4ef973): a report wrote its dispatch back in plain
    prose — ``chiamata nativa {"action":"dispatch","agent":"A60","goal":"...","wait":true}``
    — with NO quotation marks. The extractor executed that EXAMPLE: two ghost
    dispatches with the placeholder goal, plus a third at 07:50:37 that failed with
    "goal required" (the quoted call had no `goal` key). Only a JSON value that ENDS
    the message (whitespace / a closing fence / punctuation after it) is an action; a
    value embedded mid-sentence is a report ABOUT a call.
    """
    text = (text or "").strip()
    if not text:
        return None
    try:
        whole = json.loads(text)
        if isinstance(whole, dict):
            return whole
    except Exception:  # noqa: BLE001 — prose around the object is the normal case
        pass
    quotes = quotation_ranges(text)
    objs = [o for s, _e, o in tail_json_spans(text) if isinstance(o, dict)
            and not any(a <= s < b for a, b in quotes)]
    if not objs:
        return None
    for obj in reversed(objs):
        if any(k in obj for k in _ACTION_KEYS):
            return obj
    return objs[-1]


#: The marker a model's NATIVE tool-call dialect wraps its tags in — full-width
#: bars on DeepSeek V4 (`<｜｜DSML｜｜ invoke ...>`), one bar or none on drifting
#: builds (JAG-534), CORNER BRACKETS on the 2026-11-15 build
#: (`<「DSML」 invoke ...>`, session fd98ee64e89f). It lives here, in the pure text
#: layer, because TWO readers must agree on it: the agent loop (is this message a
#: call?) and reply selection (is this message an ANSWER?) —
#: `memory.stores.turn_reply`, 2026-11-08.
#:
#: 2026-11-15: `「」` was not in the class, so `is_dsml` was False for a message
#: that WAS a call. The turn ended with 2 KB of raw markup stored as the final
#: answer and painted in the chat (the operator's screenshot), instead of the two
#: shell calls being executed. Only `|`/`｜` were known; the drift is the same
#: event JAG-534 described, one alphabet further.
DSML_MARK = r"[|｜「」『』【】]{1,3}\s*DSML\s*[|｜「」『』【】]{1,3}"

#: The CLOSING half of the envelope (`</｜｜DSML｜｜parameter>`): markup just like the
#: opening tags, but the `</` between `<` and the marker made every rule above MISS it.
#: Measured 2026-12-08 (session `architect`, turn `ccddcfe030f74dd394fe002841bbdc7b`):
#: the model answered a prose line plus `{"action": "tool", "shell.exec"}` and only the
#: CLOSING tags (`</｜｜DSML｜｜parameter>`, `</｜｜DSML｜｜invoke>`, `</｜｜DSML｜｜calls>`).
#: `is_dsml`/`is_tool_markup`/`looks_like_json_action` were all False, so the harness
#: accepted it as the model's PROSE ANSWER: the verifier judged the turn incomplete
#: three times, the closing allowance ran out, and the turn stopped "⏸ Stopped while
#: still working … 1 step(s) still open" with `stop_reason="incomplete"` — a REPAIRABLE
#: malformed call reported to the operator as an unfinished answer. Prose cannot contain
#: a `DSML` marker in angle brackets: it is always machine text.
DSML_CLOSE = r"</\s*" + DSML_MARK

#: Characters INVISIBLE to the reader but fatal to every tag regex: the DeepSeek V4
#: build sprinkles a zero-width space INSIDE its own DSML marker
#: (`<｜\u200bDSML｜ invoke …>` — measured 2026-11-29, Telegram session). `\s` never
#: matches U+200B (`str.isspace()` is False), so `is_dsml` was False for a real call:
#: `_dsml_action` returned None, the loop rejected every such reply with "Your reply
#: could not be executed" and re-drove the model — 37 `retry` injections in 24 h,
#: dominated by this one markup. The tag regexes cannot see through it either, so
#: these marks are dropped before the DSML question is asked AND before it is parsed.
_INVISIBLE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")


def strip_invisible(text):
    """Remove the zero-width/invisible marks a model injects into its own markup."""
    return _INVISIBLE.sub("", str(text or ""))


def is_dsml(text):
    """True when `text` carries the model's native (DSML) tool-call markup.

    2026-12-08: an OPENING **or a CLOSING** marker counts (`DSML_CLOSE`). A reply that
    carries only the closing half of the envelope is still machine text the model meant
    as a call — accepting it as prose is what stopped the `architect` turn.
    """
    t = strip_invisible(text)
    return bool(re.search(r"<\s*" + DSML_MARK, t, re.I)
                or re.search(DSML_CLOSE, t, re.I))


def is_tool_markup(text):
    """True for any NATIVE tool-call envelope a model emits instead of JSON.

    Three dialects, all machine text: the DSML/Hermes wrapper (`<｜｜DSML｜｜
    invoke name="X">`, `<tool_call><function=…>`), the `<arg_key>K</arg_key>
    <arg_value>V</arg_value>` template (JAG-… 2026-10-31), and the bare
    `<parameter name="x">…` fragment a truncated call leaves behind. Never a
    reply: it is a call the harness already parsed and executed.
    """
    t = str(text or "")
    if not t or "<" not in t:
        return False
    if is_dsml(t):
        return True
    # 2026-11-15: marker drift is a recurring event (bars → one bar → corner
    # brackets). A message that STARTS as a tag envelope and names both `invoke`
    # and `parameter` is a call whatever glyph wraps the marker — and reply
    # selection must prefer a rejected retry over 2 KB of markup shown as the
    # answer. The window keeps a long prose answer that merely QUOTES the tags
    # out of this rule.
    head = t.lstrip()
    if head.startswith("<"):
        window = head[:2000]
        if (re.search(r"\binvoke\b", window, re.I)
                and re.search(r"\bparameter\b", window, re.I)):
            return True
    if re.search(r"<tool_call\b", t, re.I) and re.search(r"<function\s*=", t, re.I):
        return True
    if "<arg_value>" in t and "</arg_key>" in t:
        return True
    return bool(re.search(r"<parameter\s+name\s*=", t, re.I)
                and re.search(r"</?invoke\b", t, re.I))


#: The neutral token the harness writes in place of a model's native tool-call
#: markup when it must be stored or quoted back. Native markup is MACHINE text the
#: model itself emits; leaving it in the model's OWN context (a retry note that
#: quotes it, or a persisted assistant turn) re-primes the model to emit it again.
#: Measured 2026-11-29 (Telegram session `telegram`): 135 of 253 model-facing
#: messages carried the marker and EVERY turn re-sent them, so the retry churn
#: never converged (70 junk replies, 25 relayed retry notes, no convergence).
REDACTED_DSML = "[the model's native tool-call markup — removed by the harness]"


def redact_dsml(text):
    """`text` with any native tool-call marker replaced by REDACTED_DSML.

    A reply that is ENTIRELY markup becomes REDACTED_DSML; prose is returned
    unchanged. Idempotent: REDACTED_DSML carries no marker, so a second pass is a
    no-op. Use it on every path that writes a rejected reply back into the model's
    context — see the constant above for the measurement.
    """
    s = str(text or "")
    if not s or not (is_dsml(s) or is_tool_markup(s)):
        return s
    return REDACTED_DSML


def extract_json(text):
    """First JSON value in `text` (prose-tolerant, multi-object safe).

    Tolerates prose around and BETWEEN objects: returns the FIRST complete
    {"action": ...} the model emitted, so the chat/agent loop acts on it instead
    of dropping the whole turn.
    """
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001 — not plain JSON; the prose-tolerant scan below is the fallback
        pass
    objs = iter_json_objects(text)
    return objs[0] if objs else None


#: The argument names a call uses for the text a HUMAN will read. A write carries
#: the file body in `content`; a message/send in `text`/`body`/`message`.
_WRITTEN_KEYS = ("content", "text", "body", "message", "summary")


def markup_text(text):
    """The WRITTEN text a native tool call carried, or "" when it carried none.

    Measured on job J30 (2026-11-08): the coordinator's per-agent plan and A88's
    report were stored as `<｜｜DSML｜｜ invoke name="fs.write"><｜｜DSML｜｜ parameter
    name="args" …>{"path": …, "content": "# Assignment brief …"}`. The prose
    existed — INSIDE the call — so a panel can show the real brief instead of
    reporting an empty row. A call with no written payload (a shell command, a
    read) honestly returns "".
    """
    t = str(text or "")
    if not t or not is_tool_markup(t):
        return ""
    for obj in iter_json_objects(t):
        if not isinstance(obj, dict):
            continue
        found = _written_in(obj)
        if found:
            return found
        args = obj.get("args")
        if isinstance(args, dict):
            found = _written_in(args)
            if found:
                return found
    return ""


def _written_in(obj):
    for k in _WRITTEN_KEYS:
        v = obj.get(k)
        if isinstance(v, str) and len(v.strip()) >= 40:
            return v.strip()
    return ""


#: Words/phrases that mark a job aim / peer message as a PLACEHOLDER.
PLACEHOLDER_MARKERS = (
    "dummy", "placeholder", "do not create", "dont create", "tbd",
    "lorem ipsum", "xxx", "yyy", "zzz", "asdf",
)
MIN_PLACEHOLDER_CHARS = 8
MIN_PLACEHOLDER_WORDS = 2


def placeholder_reason(text):
    """The EXACT reason `text` is a placeholder/label, or "" when plausible.

    Conservative: refused only when below the size floor, or when with every
    placeholder marker removed fewer than TWO real words remain.
    """
    text = str(text or "")
    words = [w for w in text.split() if w]
    if len(text) < MIN_PLACEHOLDER_CHARS or len(words) < MIN_PLACEHOLDER_WORDS:
        return ("it is %d char(s)/%d word(s) — a label, not a task"
                % (len(text), len(words)))
    lowered = re.sub(r"[^a-z0-9]+", " ", text.lower())
    stripped = lowered
    for marker in PLACEHOLDER_MARKERS:
        stripped = stripped.replace(marker, " ")
    leftover = [w for w in stripped.split() if not w.isdigit() and len(w) > 1]
    if len(leftover) < 2:
        return ("apart from placeholder words it names no WORK (%r)" % text[:60])
    return ""


def message_placeholder_reason(text):
    """Message-door guard: refuse ONLY a bare placeholder marker.

    Unlike placeholder_reason (job aims), there is NO size/word floor: short
    legitimate peer messages ("Proceed", "Continue", "yes", "ok", "stop",
    "no", "do it") pass. Refused only when stripping every marker leaves
    fewer than TWO real words ("placeholder", "tbd", "xxx yyy").
    """
    text = str(text or "")
    lowered = re.sub(r"[^a-z0-9]+", " ", text.lower())
    if not any(marker in lowered for marker in PLACEHOLDER_MARKERS):
        return ""
    stripped = lowered
    for marker in PLACEHOLDER_MARKERS:
        stripped = stripped.replace(marker, " ")
    leftover = [w for w in stripped.split() if not w.isdigit() and len(w) > 1]
    if len(leftover) < 3:
        return ("apart from placeholder words it names no WORK (%r)" % text[:60])
    return ""

