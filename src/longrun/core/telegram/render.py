"""Telegram render layer — pure text: escaping, Markdown, the thread's rows.

The Bot API renders TEXT, so everything the channel shows is a string built here.
This module is the PURE core of the Telegram surface (no `_client`, no I/O, no
config read: the caller passes every cap), so it can be unit-tested and reasoned
about on its own; `channel.py` is the imperative shell that owns the bot, the
config and the network.

It owns two things:

  * the text layer — `esc`/`safe` (HTML escaping + the no-dead-auto-link rule),
    `md_html` (the model's Markdown → Telegram HTML), `cap_body`, `split_body`,
    `chunks`/`html_chunks` (message-budget splitting).
  * the THREAD twins of the WebUI transcript — the turn HEADER (`turn_header`:
    "TURN.1 · WORKED FOR … · <tally>", 02-chat-todos.js `_turnGroupNew`), a work
    RUN as ONE message (`run_html`/`run_label`: "2 commands, 1 harness message",
    `_seqLabel`/`_SEQ_KIND`) and the ROWS inside it (`tool_row`/`harness_row`/
    `thought_row`, 04-toolcards.js `_toolUI`/`_toolClass`). The WebUI module is the
    ONE home of each rule; this file is its only Telegram port (no JS runs here), so
    the two surfaces can be compared line by line.
"""
from __future__ import annotations

import html
import json
import re

# --------------------------------------------------------------- text layer ---
def esc(text):
    """Escape model text for Telegram HTML (never break the parser)."""
    return html.escape(str(text or ""), quote=False)


#: Telegram auto-detects bare "domain-like" tokens and turns them into clickable
#: `http://…` links. In a coding chat those tokens are NOT URLs — a tool name
#: (`memory.store`, `self.tools`), a file (`10-skilltemp.md`, `matrix.py`) — because
#: `.store`, `.tools`, `.md` and `.py` are real TLDs. The operator (2026-11-28):
#: *"non sono link manco si aprono … se c'è un iperlink deve aprirsi altrimenti non
#: è un iperlink."* Measured with `sendMessage`: a token inside `<code>`/`<pre>`
#: gets NO `url` entity (Telegram does not linkify code), while a bare token does.
#: So: a token with an EXPLICIT scheme becomes a REAL `<a>` (it opens); every other
#: dotted token is wrapped in `<code>` and Telegram leaves it alone.
_LINKY = re.compile(
    r"https?://[^\s<>()\"]+"
    r"|(?<![\w.-])[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def demote_links(src):
    """Turn accidental auto-links into code; keep real (schemed) URLs clickable.

    Single pass so an URL we just emitted as `<a href="…">` is never re-scanned
    (which would corrupt the attribute). Input is expected already HTML-escaped.
    """
    def sub(m):
        tok = m.group(0)
        if tok.startswith("http://") or tok.startswith("https://"):
            return '<a href="%s">%s</a>' % (tok.replace('"', "%22"), tok)
        return "<code>%s</code>" % tok
    return _LINKY.sub(sub, src)


def safe(text):
    """Escaped message text with accidental auto-links demoted (see `demote_links`)."""
    return demote_links(esc(text))


#: The model writes Markdown; Telegram HTML has no Markdown parser. These turn the
#: common inline/block forms into real tags so the operator reads prose, not `**`
#: and `##` junk in the middle of a sentence (reported 2026-11-28).
_MD_FENCE = re.compile(r"```[ \t]*[^\n]*\n(.*?)```", re.S)
_MD_INLINE = re.compile(r"`([^`\n]+)`")
_MD_IMAGE = re.compile(r"!\[([^\]\n]*)\]\((https?://[^)\s]+)\)")
_MD_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_MD_HEAD = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.M)
_MD_RULE = re.compile(r"^[ \t]{0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$", re.M)
_MD_QUOTE = re.compile(r"^[ \t]{0,3}(?:&gt;|>)[ \t]?", re.M)
_MD_BOLD = re.compile(r"\*\*([^*\n]+)\*\*")
_MD_BOLD2 = re.compile(r"(?<![\w_])__([^_\n]+)__(?![\w_])")
_MD_STRIKE = re.compile(r"~~([^~\n]+)~~")
_MD_ITALIC = re.compile(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])")
_MD_ITALIC2 = re.compile(r"(?<![\w_])_([^_\n]+)_(?![\w_])")


def md_html(text):
    """Render the model's Markdown as Telegram HTML.

    The text is ESCAPED FIRST, so anything the model wrote as `<b>` stays visible
    instead of becoming markup; every tag emitted below is ours. Code spans/fences
    are parked in placeholders before the emphasis rules run, so a `**` inside code
    is never bolded. A blockquote `>` line becomes a plain `▎` bar: Telegram cannot
    nest blockquotes and the reasoning already lives inside one.
    """
    src = esc(text)
    saved = []

    def keep(frag):
        saved.append(frag)
        return "\x00%d\x00" % (len(saved) - 1)

    src = _MD_FENCE.sub(lambda m: keep("<pre>%s</pre>" % m.group(1).rstrip("\n")), src)
    src = _MD_INLINE.sub(lambda m: keep("<code>%s</code>" % m.group(1)), src)
    src = _MD_IMAGE.sub(
        lambda m: keep('<a href="%s">%s</a>'
                       % (m.group(2).replace('"', "%22"), m.group(1) or m.group(2))), src)
    src = _MD_LINK.sub(
        lambda m: keep('<a href="%s">%s</a>'
                       % (m.group(2).replace('"', "%22"), m.group(1))), src)
    src = _MD_HEAD.sub(lambda m: "<b>%s</b>" % m.group(1).strip(), src)
    src = _MD_RULE.sub("────────", src)
    src = _MD_QUOTE.sub("▎ ", src)
    src = _MD_BOLD.sub(r"<b>\1</b>", src)
    src = _MD_BOLD2.sub(r"<b>\1</b>", src)
    src = _MD_STRIKE.sub(r"<s>\1</s>", src)
    src = _MD_ITALIC.sub(r"<i>\1</i>", src)
    src = _MD_ITALIC2.sub(r"<i>\1</i>", src)
    # Neutralize accidental auto-links on the plain text (parked code/links are absent
    # here, so their contents are never touched); a real schemed URL becomes a <a>.
    src = demote_links(src)
    for i, frag in enumerate(saved):
        src = src.replace("\x00%d\x00" % i, frag)
    return src


# ------------------------------------------------------------ the web card ----
#: The WebUI `_webBody`/`_sourcesRows` twin. A web card in the WebUI is not a blob of
#: JSON: it is the HIT ROWS (title, host, the `wN` id, the snippet), and an answer that
#: used the web carries a `Sources · N` fold — the content of the "tools subwindow" for
#: a web tool. Telegram never linkifies a URL inside `<code>`/`<pre>` (see
#: `demote_links`), which is why these rows are emitted as HTML LINES, never inside a
#: `<pre>`: the operator's standing rule is that a link must OPEN.
WEB_LIMIT = 5


def web_hits(data):
    """Every hit of a web payload, deduped by URL (the WebUI `_sourcesRows` twin)."""
    d = data if isinstance(data, dict) else {}
    out, seen = [], set()
    for group in d.get("groups") or []:
        if not isinstance(group, dict):
            continue
        for r in group.get("results") or []:
            if not isinstance(r, dict):
                continue
            url = str(r.get("url") or "")
            if not url or url in seen:
                continue
            seen.add(url)
            out.append({"id": str(r.get("id") or ""), "title": str(r.get("title") or url),
                        "url": url, "host": str(r.get("host") or host_of(url)),
                        "snippet": str(r.get("snippet") or "")})
    for page in d.get("pages") or []:
        if not isinstance(page, dict) or not page.get("ok"):
            continue
        url = str(page.get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({"id": "", "title": url, "url": url,
                    "host": str(page.get("host") or host_of(url)), "snippet": ""})
    return out


def web_lines(hits, limit=WEB_LIMIT, cited=()):
    """The hit rows as Telegram HTML lines: `• <a>Title</a> — host · <code>wN</code>`."""
    marks = set(cited or ())
    rows = list(hits or [])
    lines = []
    for r in rows[:max(0, int(limit))]:
        rid = str(r.get("id") or "")
        line = '• <a href="%s">%s</a>' % (str(r.get("url") or "").replace('"', "%22"),
                                          esc(r.get("title") or r.get("url")))
        meta = " · ".join(x for x in (esc(r.get("host") or ""),
                                      ("<code>%s</code>" % esc(rid)) if rid else "") if x)
        if meta:
            line += " — " + meta
        if rid and rid in marks:
            line = line.replace("• ", "• ★ ", 1)   # cited by the answer (the WebUI sorts those first)
        lines.append(line)
        if r.get("snippet"):
            lines.append("   <i>%s</i>" % safe(flat(r["snippet"])[:200]))
    rest = len(rows) - int(limit)
    if rest > 0:
        lines.append("⋯ %d more" % rest)
    return lines


def sources_html(hits, answer=""):
    """The `Sources · N` fold under an answer that used the web — `_attachSources` twin."""
    rows, seen = [], set()
    for r in list(hits or []):
        url = str((r or {}).get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        rows.append(r)
    if not rows:
        return ""
    cited = re.findall(r"\[(w\d+)\]", str(answer or ""))
    order = {c: i for i, c in enumerate(cited)}
    rows.sort(key=lambda r: order.get(str(r.get("id") or ""), 999))
    body = "\n".join(web_lines([r for r in rows if r is not None], limit=8, cited=cited))
    return "<b>Sources · %d</b>\n<blockquote expandable>%s</blockquote>" % (len(rows), body)


# ------------------------------------------------------------- tool text ------
#: The argument keys worth showing on a row's header line, in order.
#: `aim` is last: a subagent delegation carries its brief as `aim` (the chat loop
#: emits `{"aim": …, "max_steps": …, "role": …}`), so without it the row read only
#: "subagent" with no hint.
TOOL_HINT_KEYS = ("command", "cmd", "path", "file", "query", "q", "pattern",
                  "url", "goal", "title", "name", "id", "aim")


def tool_hint(args):
    """A one-line human hint for a tool row: the command, path, query…"""
    a = args if isinstance(args, dict) else {}
    for key in TOOL_HINT_KEYS:
        value = a.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:70]
    steps = a.get("steps")
    if isinstance(steps, list) and steps:
        bits = ["%s %s" % (s.get("id"), s.get("status")) for s in steps[:3]
                if isinstance(s, dict) and s.get("id")]
        if bits:
            return ", ".join(bits)[:70]
    return ""


def tool_body(args, output=""):
    """The COLLAPSED detail of a tool row: the command/args, then the output."""
    a = args if isinstance(args, dict) else {}
    lines = []
    cmd = a.get("command") or a.get("cmd")
    if isinstance(cmd, str) and cmd.strip():
        lines.append("$ " + cmd.strip())
    elif a:
        try:
            # indented: the expanded row reads as a list, not one long line
            blob = json.dumps(a, ensure_ascii=False, indent=1)
        except Exception:  # noqa: BLE001 — an unserialisable arg is shown raw
            blob = str(a)
        if blob and blob != "{}":
            lines.append(blob)
    if output:
        if lines:
            lines.append("")
        lines.append(str(output).rstrip())
    return "\n".join(lines)


def cap_body(text, cap):
    """Cap a row's collapsed detail and SAY how much was cut (never a silent loss)."""
    text = str(text or "")
    if len(text) <= cap:
        return text
    return text[:cap].rstrip() + "\n… (%d chars)" % len(text)


def clean_output(tool, text):
    """Drop the tool backend's own banner: the row's label already states it."""
    lines = str(text or "").splitlines()
    if lines and lines[0].startswith("[%s]" % tool):
        lines = lines[1:]
    if lines and lines[0].startswith("stdout: "):
        lines[0] = lines[0][len("stdout: "):]
    return "\n".join(lines).strip()


# --------------------------------------------------------------- chunking -----
def strip_tags(text):
    return re.sub(r"<[^>]+>", "", str(text or ""))


def chunks(text, size):
    """Split one answer into Telegram-sized pieces (never empty)."""
    text = str(text or "")
    if not text:
        return ["(empty)"]
    return [text[i:i + size] for i in range(0, len(text), size)]


def html_chunks(text, limit):
    """Split an HTML body on BLOCK boundaries (never inside a tag)."""
    text = str(text or "")
    if len(text) <= limit:
        return [text]
    out, cur = [], ""
    for part in text.split("\n\n"):
        piece = part if not cur else "\n\n" + part
        if cur and len(cur) + len(piece) > limit:
            out.append(cur)
            cur = part
        else:
            cur += piece
    if cur.strip():
        out.append(cur)
    return out or [text]


def split_body(text, first_size, rest_size):
    """Split the answer on PARAGRAPH boundaries when one is close enough.

    The first piece leaves room for header/block, the rest use the full width. A long
    reply now breaks between blocks instead of mid-sentence; a hard cut stays the
    fallback for a single huge paragraph. Never returns an empty list.
    """
    text = str(text or "")
    if not text:
        return [""]
    out, rest, size = [], text, first_size
    while len(rest) > size:
        cut = rest.rfind("\n\n", 0, size)
        if cut < size // 2:
            cut = rest.rfind("\n", 0, size)
        if cut < size // 2:
            cut = size
        out.append(rest[:cut])
        rest = rest[cut:].lstrip("\n")
        size = rest_size
        if not rest:
            break
    if rest:
        out.append(rest)
    return out


# ------------------------------------------------------- thread rows (WebUI) --
# The WebUI renders a turn as a `details.tgroup` header ("Turn.N · worked for … ·
# <tally>") plus RUNS of work rows grouped in a `details.seqgroup` whose summary is
# the run's own label ("1 command, 2 harness messages"); every row is a friendly
# label ("Command executed") with its detail folded behind it. The Bot API has no
# DOM, so these are the surface twins of that ONE rule: a run is ONE message whose
# label stays visible and whose `<blockquote expandable>` folds the rows. Telegram
# blockquotes cannot NEST, so a row's detail is a bare `<pre>` inside the run's own
# fold — one fold per run, exactly like the WebUI's group.


def flat(s):
    """One line, whitespace collapsed (a hint must never wrap a row)."""
    return " ".join(str(s or "").split())


def base_name(p):
    """The file's NAME (the WebUI `_baseName` twin: a row names the file, not the path)."""
    parts = [x for x in str(p or "").replace("\\", "/").split("/") if x]
    return parts[-1] if parts else ""


def host_of(u):
    """The host of a URL, `www.` stripped (the WebUI `_hostOf` twin)."""
    s = str(u or "")
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://([^/]+)", s)
    host = m.group(1) if m else s.split("/")[0]
    return re.sub(r"^www\.", "", host)


def dur_label(s):
    """The WebUI `_turnDurLabel` twin: "0.0s", "1m 05s"."""
    try:
        n = float(s)
    except (TypeError, ValueError):
        return ""
    if not n >= 0:
        return ""
    if n < 60:
        return "%.1fs" % n
    m = int(n // 60)
    r = int(round(n - m * 60))
    return "%dm %02ds" % (m, r)


def tool_class(t):
    """The tool's tally bucket — the WebUI `_toolClass` twin."""
    t = str(t or "")
    if t == "fs.read":
        return "read"
    if t in ("fs.write", "fs.edit"):
        return "edit"
    if t in ("glob", "glob.list"):
        return "list"
    if t.startswith(("grep", "search")):
        return "search"
    if t in ("shell", "shell.exec"):
        return "cmd"
    if t in ("web", "web.search"):
        return "web"
    if t.startswith("web."):
        return "open"
    if t in ("dispatch", "subagent"):
        return "delegate"
    return "other"


#: The header tally's words per bucket (the WebUI `_TALLY_LABEL` twin).
TALLY_LABEL = {
    "read": ("file read", "files read"), "edit": ("file edited", "files edited"),
    "list": ("folder listed", "folders listed"), "search": ("search", "searches"),
    "cmd": ("command", "commands"), "web": ("web search", "web searches"),
    "open": ("page opened", "pages opened"), "delegate": ("delegation", "delegations"),
    "other": ("step", "steps"),
}

#: The run label's words per bucket (the WebUI `_SEQ_KIND` twin). A bucket absent
#: here keeps the raw tool id ("2 agent.get") — never a naive plural.
SEQ_WORD = {
    "read": ("file read", "files read"), "edit": ("file written", "files written"),
    "list": ("folder listed", "folders listed"), "search": ("search", "searches"),
    "cmd": ("command", "commands"), "web": ("web search", "web searches"),
    "open": ("page opened", "pages opened"),
}


def tally_text(counts):
    """The header tally ("2 steps · 3 files read") — the WebUI `_turnTallyText` twin."""
    out = []
    for k, n in (counts or {}).items():
        one, many = TALLY_LABEL.get(k, TALLY_LABEL["other"])
        out.append("%d %s" % (n, one if n == 1 else many))
    return " · ".join(out)


def row_unit(tool):
    """The run label's (one, many) words for a tool id (the WebUI `_seqKindLabel` twin)."""
    t = str(tool or "")
    u = None if t.startswith(("todo.", "model.")) else SEQ_WORD.get(tool_class(t))
    return u or (t or "tool call", t or "tool calls")


def row_label(tool, args):
    """The row's human label — the WebUI `_toolUI` twin (a verb, never the raw id).

    An unknown tool keeps its raw name (the WebUI's `dot` fallback), so a new Matrix
    tool never breaks the row.
    """
    t = str(tool or "tool")
    a = args if isinstance(args, dict) else {}
    if t == "fs.read":
        return ("Read " + base_name(a.get("path"))).strip()
    if t == "fs.write":
        return ("Wrote " + base_name(a.get("path"))).strip()
    if t == "fs.edit":
        return ("Edited " + base_name(a.get("path"))).strip()
    if t in ("glob", "glob.list"):
        return "Listed " + (base_name(a.get("path") or a.get("pattern")) or ".")
    if t.startswith(("grep", "search")):
        q = flat(a.get("query") or a.get("pattern"))
        return "Searched files" + ((' "%s"' % q) if q else "")
    if t in ("shell", "shell.exec"):
        return "Command executed"
    if t in ("web", "web.search"):
        q = flat(a.get("query"))
        qs = a.get("queries") if isinstance(a.get("queries"), list) else []
        if not q and qs:
            q = flat(qs[0])
        return ("Searched Web" + ((' "%s"' % q) if q else "")
                + ((" (+%d)" % (len(qs) - 1)) if len(qs) > 1 else ""))
    if t.startswith("web."):
        return "Opened " + (host_of(a.get("url")) or "page")
    if t in ("dispatch", "subagent"):
        who = flat(a.get("agent") or a.get("name") or a.get("role"))
        brief = flat(str(a.get("aim") or a.get("goal") or "").split("\n")[0])[:64]
        return (("Delegated" if t == "dispatch" else "Subagent")
                + ((" to " + who) if who else "") + ((" · " + brief) if brief else ""))
    if t.startswith("matrix"):
        return "Matrix · " + t.split(".")[-1]
    if t in ("job.get", "job.create", "job.dispatch"):
        j = flat(a.get("job") or a.get("id"))
        return t + ((" " + j) if j else "")
    return t


#: The WebUI `_HARNESS_SCOPE` twin — how an inject kind is named in a harness row.
HARNESS_SCOPE = {"observation": "Observation", "nudge": "Nudge", "continue": "Continue",
                 "system": "System", "inject": "Inject",
                 "compacted history": "Compacted history", "verifier": "Verifier"}


def harness_scope(k):
    s = str(k or "")
    return HARNESS_SCOPE.get(s, (s[:1].upper() + s[1:]) if s else "Inject")


def tool_row(tool, args, state, detail="", output="", hint="", *, cap, data=None):
    """One tool row: its friendly label, the hint/detail line, its folded detail.

    A WEB tool whose `data` carries hits renders them as LINK ROWS (the WebUI
    `_webBody` twin) INSTEAD of the raw args/output blob — the row is that tool's
    "subwindow" — and the hits ride the row as `web`, so the answer can carry the
    `Sources · N` fold.
    """
    a = args if isinstance(args, dict) else {}
    hits = web_hits(data)
    label = row_label(tool, a)
    if hits:
        n = len(hits)
        detail = " · ".join(x for x in ("%d result%s" % (n, "" if n == 1 else "s"), detail) if x)
    meta = " · ".join(x for x in (hint or tool_hint(a), detail) if x)
    icon = {"call": "⚙", "ok": "✅", "fail": "❌"}.get(state, "⚙")
    html_text = "%s <b>%s</b>" % (icon, safe(label))
    if meta:
        html_text += " · <i>%s</i>" % safe(meta)
    if hits:
        html_text += "\n" + "\n".join(web_lines(hits))
    else:
        body = cap_body(tool_body(a, clean_output(tool, output) if output else ""), cap)
        if body:
            html_text += "\n<pre>%s</pre>" % esc(body)
    row = {"kind": "tool", "tool": str(tool or "tool"), "label": label,
           "unit": row_unit(tool), "state": state, "html": html_text}
    if hits:
        row["web"] = hits
    return row


def harness_row(inject_kind, text, role="", *, cap):
    """One harness row — the WebUI `details.hinj` summary twin ("harness Observation · user")."""
    scope = harness_scope(inject_kind)
    who = str(role or ("system" if inject_kind in ("system", "compacted history") else "user"))
    label = "harness %s · %s" % (scope, who)
    html_text = "📥 <b>harness</b> %s · %s" % (safe(scope), safe(who))
    if text:
        html_text += "\n<pre>%s</pre>" % esc(cap_body(text, cap))
    return {"kind": "harness", "label": label,
            "unit": ("harness message", "harness messages"), "state": "ok",
            "html": html_text}


def thought_row(text):
    """One chain-of-thought row — the WebUI `details.think` twin."""
    return {"kind": "thought", "label": "Thought", "unit": ("thought", "thoughts"),
            "state": "", "html": "💭 <b>Thought</b>\n<pre>%s</pre>" % esc(text)}


def run_label(rows):
    """A run's label — the WebUI `_seqLabel` twin.

    A single row keeps its OWN label ("Command executed", "harness Observation ·
    user"); several rows are counted by kind in first-seen order ("2 commands,
    1 harness message"), so the folded run still says what it did.
    """
    rows = rows or []
    if not rows:
        return "steps"
    if len(rows) == 1:
        return str(rows[0].get("label") or "1 step")
    order, count = [], {}
    for r in rows:
        one, many = r.get("unit") or ("step", "steps")
        if one not in count:
            count[one] = {"n": 0, "one": one, "many": many}
            order.append(one)
        count[one]["n"] += 1
    return ", ".join(
        "%d %s" % (count[k]["n"], count[k]["one"] if count[k]["n"] == 1 else count[k]["many"])
        for k in order)


def run_html(rows, max_chars):
    """A run as ONE message: the label stays visible, the rows fold behind it.

    Telegram folds the first lines of a `<blockquote expandable>` and hides the rest
    behind "show more", so the label is chosen to NAME the collapsed work, and a cut
    tail is counted explicitly (never a silent loss).
    """
    rows = rows or []
    cap = max(200, max_chars - 400)
    shown, cut, body = list(rows), 0, "\n".join(r.get("html") or "" for r in rows)
    while len(shown) > 1 and len(body) > cap:
        shown = shown[:-1]
        cut += 1
        body = "\n".join(r.get("html") or "" for r in shown)
    tail = ("\n… (%d more row%s)" % (cut, "" if cut == 1 else "s")) if cut else ""
    return "▾ <b>%s</b>\n<blockquote expandable>%s%s</blockquote>" % (
        safe(run_label(rows)), body, tail)


def turn_header(no, dur=None, tally=""):
    """The turn's own header — the WebUI `details.tgroup` summary twin ("TURN.1 · …")."""
    if dur is None:
        return "🔵 <b>TURN.%d</b> · <i>working…</i>" % no
    line = "⚪ <b>TURN.%d</b> · <b>WORKED FOR %s</b>" % (no, dur_label(dur) or "0.0s")
    if tally:
        line += " · " + safe(tally.upper())
    return line


#: The answer's turn-footer vocabulary — the WebUI `STOP_LABEL` twin
#: (webui/assets/app/14-models-approvals.js). The two GOAL branches there read the
#: live goal bar (`goalVisible()`/`goalVerdictOk()`); on Telegram the same fact
#: arrives as the `goal.verified`/`goal.unverified` VERDICT ROW beside the answer, so
#: `goal_reached` maps to the plain "✓ work complete" the WebUI uses with no goal set.
STOP_LABEL = {"goal_reached": "✓ work complete", "no_progress": "⚠ no progress",
              "budget": "⏱ budget exhausted", "blocked": "✕ blocked",
              "user_stop": "⏹ stopped by you", "step_budget": "⏱ step budget",
              "open_todos": "⏸ stopped with open steps",
              "incomplete": "⚠ incomplete (verifier)",
              "goal_unverified": "⚠ goal not verified",
              "goal_budget": "⏱ goal round budget",
              "blocked_repeat": "⏹ stopped re-issuing a failed call",
              "same_call_repeat": "⏹ stopped re-issuing a successful call",
              "failed_repeat": "⏹ stopped repeating a failing call",
              "model_error": "⚠ model call failed"}


def stop_label(reason):
    """The WebUI `stopLabel` twin (an unknown reason prints itself, never nothing)."""
    return STOP_LABEL.get(str(reason or ""), str(reason or ""))


def tok_label(n):
    """The WebUI `_turnTokLabel` twin: `3.4M`, `1.2k`, `512`."""
    try:
        v = float(n)
    except (TypeError, ValueError):
        return ""
    if not v > 0:
        return ""
    if v >= 1000000:
        return "%.2fM" % (v / 1000000)
    if v >= 1000:
        return ("%.0fk" if v >= 10000 else "%.1fk") % (v / 1000)
    return str(int(round(v)))


def turn_foot(summary):
    """The line UNDER the answer — the WebUI `_turnFoot` twin.

    `chat.final` carries the same summary the persisted assistant message's `meta`
    does, so this is the live and the reloaded shape at once: the stop line, the
    duration, the rounds, the steps and the tokens. Empty string when the turn
    reported none (an old frame, a parked turn) — never an invented number.
    """
    s = summary or {}
    bits = []
    if s.get("stop_reason"):
        bits.append(stop_label(s["stop_reason"]))
    if s.get("duration_s") is not None:
        bits.append("turn took " + (dur_label(s["duration_s"]) or "0.0s"))
    it = s.get("iterations")
    if it is not None:
        bits.append("%s %s" % (it, "round" if _int(it) == 1 else "rounds"))
    st = s.get("steps")
    if st is not None:
        bits.append("%s %s" % (st, "step" if _int(st) == 1 else "steps"))
    tk = tok_label(s.get("tokens"))
    if tk:
        bits.append(tk + " tok")
    return " · ".join(bits)


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return -1


def note_row(kind, text):
    """A VISIBLE note line for the three kinds the WebUI draws as `div.hnote`.

    `None` for every other kind (the caller folds it into the run). The WebUI keeps
    these three OUT of a folded chip on purpose (2026-12-13: *"il verifier message non
    lo vedo nell'harness ci vuole un tag verifier"*); a Telegram run IS a collapsed
    fold, so the twin is its own visible message — same sentence, same order, readable
    without a tap (the operator's own "visible" requirement).
    """
    k = str(kind or "")
    body = str(text or "").strip()
    if k == "verifier":
        body = re.sub(r"^\[harness\]\s*", "", body, flags=re.I)
        return "<b>harness Verifier</b> " + safe(body)
    if k == "report.audit":
        body = re.sub(r"^harness:\s*", "", body, flags=re.I)
        return "⚠ <b>report audit</b>: " + safe(body)
    if k == "model-fallback":
        body = re.sub(r"^\[harness\]\s*", "", body, flags=re.I)
        return "⚠ " + safe(body)
    return None


def goal_verdict_html(ok, detail):
    """The WebUI `_goalVerdictRow` twin — the independent verdict of the goal.

    A VISIBLE state line plus the detail folded behind it: the objective, how the
    check was made, and what it could not confirm (the items the agent must still
    close). `detail` is the `goal.verified`/`goal.unverified` payload.
    """
    d = detail or {}
    state = ("goal verified — the independent check passed" if ok
             else "goal NOT verified — the independent check did not pass")
    lines = []
    if d.get("objective"):
        lines.append("objective: " + str(d["objective"]))
    if d.get("how"):
        lines.append(str(d["how"]))
    miss = [str(m).strip() for m in (d.get("missing") or []) if str(m).strip()]
    if miss:
        lines.append("missing:\n" + "\n".join("  • " + m for m in miss))
    text = "%s <b>harness Verifier</b> · %s" % ("✅" if ok else "⚠️", safe(state))
    if lines:
        text += "\n<blockquote expandable><pre>%s</pre></blockquote>" % esc("\n".join(lines))
    return text
