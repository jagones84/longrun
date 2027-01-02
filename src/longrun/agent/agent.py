"""The agent core — prompts, the chat loop and the multi-step agent run.

Owns the system / planner / harness prompts and their assembly (`system_prompt`,
`rules_context`, `harness_wrap`, `assemble_turn`), the single-shot chat turn
(`chat_once`), the plan generator (`generate_plan`) and the autonomous multi-step
loop with its tools (`agent_run`, `apply_agent_action`), plus the todo / offload /
reflection / pivot helpers. Extracted from ``server.py`` (JAG-380).

It reaches back into ``server`` for the five app-level names it does not own —
``VERSION``, ``stream_with_fallback`` and the prompt/context helpers
``chat_system_prompt`` / ``chat_tool_context`` / ``context_display`` (the latter three live
in ``httpapi`` and are re-exported by ``server``). They are read through the live
module object (``_server().<name>``) so test monkeypatches on ``server.<name>``
keep taking effect; ``_server()`` resolves the module lazily, so this module holds
no eager import edge back to ``server``. Everything else is stdlib or a sibling
module.
"""
import hashlib
import json
import logging
import os
import re
import sys
import time
import uuid
from collections import Counter

from longrun.core import api_v02
from longrun.util import osutil
from longrun.model import routing
from longrun.model import context_limits as ctx_limits
# 2027-01-01: image attachments are PREPARED before they ride a turn (scale down +
# JPEG re-encode, config/images.yaml) — ONE owner of "an image path becomes wire
# content", so no caller can inject the raw bytes again.
from longrun.model import imageprep
from longrun.plan import taskgraph
from longrun.plan import verify as plan_verify
from longrun.harness import shellread
from longrun.core.events import publish
from longrun.util.paths import DATA_DIR, SESSIONS_DIR
from longrun.util.paths import REPO_ROOT as REPO
from longrun.model.rllm import router_stream, context_budget, default_model
from longrun.model.rllm import model_supports_vision
# JAG-465: read the compaction policy through the MODULE, never `from ... import
# AUTOCOMPACT_PCT` — it is a PEP-562 lazy attribute backed by config/compaction.yaml,
# and binding it at import time would freeze the threshold for the process lifetime.
from longrun.model import rllm as _rllm
from longrun.util.steering import is_aborted, has_steer, abort_reason
from longrun.util.fswrite import write_json
from longrun.memory.stores import (FINISH_SUMMARY_KEYS as _FINISH_SUMMARY_KEYS,
                     trunc, chat_workspace, store_path, tool_event,
                     append_message, drop_inject, load_plan, load_tasks,
                     persist_inject, persist_tool_card, save_plan, save_session,
                     save_tasks, append_report_audit)
from longrun.util.textkit import (DSML_MARK, REDACTED_DSML, extract_action_json,
                                  extract_json, action_args,
                                  is_dsml, is_tool_markup, json_value_end,
                                  mask_quotations, redact_dsml, strip_invisible,
                                  tail_json_spans)
from longrun.util.tracing import RunTrace, real_prompt_tokens, set_real_tokens

# The STATIC prompt text lives in `agent/prompts.py` (split out of this file
# 2026-12-08: the agent core is 9.6k lines of LOGIC and its prompt data sat in the
# middle of it). This module RE-EXPORTS every constant, so `model/prompt.py`,
# `core/server.py` and the tests keep importing them from here and no duplicated
# list of names has to be kept in sync — the ONE home of the text is prompts.py.
from longrun.agent.prompts import (  # noqa: F401 — re-export, not a use
    SYSTEM_PROMPT, PMCP_PROMPT, RULES_POLICY, PLANNER_PROMPT, MEMORY_POLICY,
    SKILLS_POLICY, CHAT_TOOL_PROMPT, TASK_POLICY, VERIFY_POLICY, HONESTY_POLICY,
    SECURITY_POLICY, ENGINEERING_POLICY)


# ------------------------------------------------------------- agent core ----

#: Round 164: a per-turn trace entry keeps the head of its observation for the
#: report audit. It is NOT a model-facing cut (the model still receives the full
#: observation through the offload path); this only bounds the audit's copy.
_TURN_TRACE_OBS_CAP = 4000


def system_prompt():
    """Base system prompt, plus the PMCP block only when the gateway can answer.

    JAG-159: the client name is whatever the config spells it (`PMCP` in the
    tracked config, lowercase in old ones), so the match ignores case — a presence
    check on a lowercase literal silently dropped the block for every uppercase
    client (verified live 2026-11-10: `connected=true, tools=26`, prompt without
    it). Presence is not usability either: a disabled, disconnected or tool-less
    gateway advertises nothing, or the model burns turns on a `catalog_search`
    that cannot return anything (R5).
    """
    try:
        from longrun.interop import mcp_client
        clients = mcp_client.get_manager().status().get("clients") or {}
        info = next((v for k, v in clients.items()
                     if str(k).strip().lower() == "pmcp"), None) or {}
        if (info.get("enabled", True) and info.get("connected")
                and int(info.get("tools") or 0) > 0):
            return SYSTEM_PROMPT + PMCP_PROMPT
    except Exception:  # noqa: BLE001 — never break the prompt
        pass
    return SYSTEM_PROMPT


def rules_context(sess=None, ws=None):
    """JAG-114/115/125: rules block for the prompt, ALWAYS carrying the paths.

    `ws` (or the session's own workspace) selects the project; without either the
    global default workspace is used. Uses `rules_prompt_block` (never empty) so
    the model always sees where the global/project rules and their AGENTS.md
    additions (also loaded, additive) live — not just their text.
    """
    try:
        from longrun.memory import rules as rules_mod
        return rules_mod.rules_prompt_block(ws=ws or rules_mod.resolve_workspace(sess))
    except Exception:  # noqa: BLE001 — rules must never break a prompt
        return ""

def matrix_context(ws=None):
    """JAG-497: the Matrix dynamic-rules block for prompt paths that do NOT go
    through `prompt.render_sections` — the standalone planner and the delegated
    subagent loop. Without this a `.Matrix/rules/` rule reached the chat but
    never the agents it dispatches, so every rule had only half its reach.
    """
    try:
        from longrun.core import matrix as matrix_mod
        return matrix_mod.prompt_section_text(ws=ws)
    except Exception:  # noqa: BLE001 — a prompt section must never break a turn
        return ""

# JAG-79: the model knew the `skills` TOOL existed but the system prompt never
# told it WHICH skills are installed, so it never used them (e.g. superpowers,
# brainstorming, tdd). We now inject the live skills list + this directive.
# JAG-80: how long a chat turn waits for a human approval before moving on.
# The gate's own timeout is 300s (approvals.timeout_secs) — waiting that long in
# the chat stream was experienced as "si blocca" and let mobile NAT kill the SSE.
CHAT_APPROVAL_WAIT = 30

# JAG-375: the steer/abort inboxes moved to `steering.py` (imported above).


def self_summary():
    """Compact self-knowledge block injected into the system prompt (v0.5).

    2026-11-07: the version is READ (`server.VERSION` -> `longrun.__version__`),
    never typed. This line said "Longrun v0.6" while `/api/self` answered 1.0.0,
    so every agent carried a false self-image (found live in A54's context).
    """
    return (
        "## Self-knowledge\n"
        "Self-knowledge: you are Longrun v%s, a local agent harness installed "
        "at the repo path %s on this DGX Spark. Data dir: %s. Tool policy: "
        "config/tools.yaml; model routing: config/routing.yaml; external MCP "
        "servers: config/mcp_clients.yaml (add a stdio command or HTTP url entry, "
        "tools appear as <client>__<tool>; then reload via POST /api/tools or "
        "restart with %s, unit file "
        "deploy/longrun.service, port 8790). Skills: `skills.list` / `skills.read` / `skills.search` "
        "manage agent skills from skills/<category>/<name>/SKILL.md. Harness-"
        "native tools are all namespaced `<namespace>.<subtool>` in "
        "registry.TOOL_SCHEMAS + tools.py. Full self report: GET /api/self or "
        "`self.info` (the `self` tool)."
    ) % (_server().VERSION, REPO, DATA_DIR, osutil.service_hint())


def self_knowledge():
    """Full self report: paths, config, docs, service state, extension recipe."""
    from longrun.tools import tools as _tmod
    info = dict(_tmod.self_tool({"action": "info"}, None))
    for k in ("ok", "backend", "sandboxed", "exit_code", "stdout", "stderr"):
        info.pop(k, None)
    # c53be88e03e4: the harness's own FRICTION — the failure register (ranked by
    # UNRECOVERED waste) — was readable in the WebUI and through the
    # `self {action:"failures"}` TOOL, but `/api/self` (`forge.py self`, the
    # operator's daily command) never carried it, so the terminal could not say
    # WHAT the harness keeps failing at. Add a COMPACT `failures` block — the
    # register's corpus size, the top 5 rows and the capped human lines.
    # ROUTE-ONLY: the agent's `self.info` (`self_tool`, action=info) is untouched, so
    # the model's context is NOT bloated (the register is a diagnostic, not prompt
    # material).
    try:
        rep = _tmod.self_tool({"action": "failures"}, None)
        reg = rep.get("failures") or {}
        rows = reg.get("issues") or []
        info["failures"] = {
            "sessions": reg.get("sessions"),
            "runs": reg.get("runs"),
            "top": [{"id": r.get("id"), "tool": r.get("tool"), "family": r.get("family"),
                     "severity": r.get("severity"), "count": r.get("count"),
                     "recovery_rate": r.get("recovery_rate"), "check": r.get("check"),
                     "action": r.get("action")} for r in rows[:5]],
            "lines": (rep.get("failure_lines") or [])[:5],
            "note": ("the harness's own friction, ranked by unrecovered waste; the FULL "
                     "register (every family) is `self {action:\"failures\"}`"),
        }
    except Exception:  # noqa: BLE001 — a self report must never fail on this
        pass
    return info


def context_summary(session_id=None, graph_key=None):
    """Harness state injected into EVERY prompt.

    JAG-63: the persistent task list (the graph) is the single TODO the model
    owns. It is re-injected on every turn, so the model never forgets it across
    compaction or restarts. The old parallel `tasks.json` board is no longer
    injected here (it was the source of the "graph vs todo" confusion).

    JAG-276: `state_block` wraps this and injects it into the CURRENT user turn
    (not the system prompt) so the system prompt + transcript stay cache-stable.
    """
    lines = []
    key = graph_key or session_id
    g = None
    if key:
        try:
            g = taskgraph.load(key)
        except Exception:  # noqa: BLE001 — context must never break a turn
            g = None
    if g:
        todos = taskgraph.render_todos(g, compact=True)
        if todos:
            lines.append(todos)
    # 2026-12-08: the ORIGINAL goal text rides the LAST USER TURN, not the
    # transcript: compaction never rewrites this block (it is rebuilt from the
    # goal record on every turn), so the objective cannot be summarized away.
    goal_pin = _goal_pin_text(session_id or graph_key)
    if goal_pin:
        lines.append(goal_pin)
    goal_block = _goal_block(session_id or graph_key)
    if goal_block:
        lines.append(goal_block)
    doc_block = _document_block(session_id or graph_key)
    if doc_block:
        lines.append(doc_block)
    # v657: EVERY user prompt re-carries the standing REFERENCE text — the project
    # rules and the session's ROLE.md. The system prompt already carries them
    # (sections `rules` and `agent-role`), but the operator wants the copies to
    # ride the LAST user turn too: compaction or a provider-side context rewrite
    # can drop system sections, and the task list lives here anyway, so the
    # rules travel with the part of the prompt that is rebuilt EVERY turn.
    ref = _reference_block(session_id=key, graph_key=graph_key)
    if ref:
        lines.append(ref)
    return "\n".join(lines) if lines else "(no task list yet)"


#: The tool NAME written where a KEY belongs: `{"action":"tool","shell.exec",
#: "args":{…}}`. The intent is unambiguous (a bare JSON string right after
#: `"action":"tool"` is the tool), but the text is NOT valid JSON, so `json.loads`
#: fails. Measured live 2026-11-02 (session 777378644e9c): the model emitted this
#: shape three replies in a row — `{"action":"tool","shell.exec","args":…}` twice
#: and a variant — while the harness only answered "That JSON was invalid or
#: incomplete (it did not parse)". The four-invalid-reply breaker then killed an
#: INCOMPLETE goal with `no_valid_action`, and the operator watched three bare
#: RETRY messages with nothing between them. Same rule as the `<arg_key>` dialect
#: (c9e9d08b20a8) and the `<action>tool</action> + JSON` envelope (214c26d2a697): READ the shape the
#: model actually wrote instead of dying on it.
_MISPLACED_NAME_RE = re.compile(
    r'(\{\s*"action"\s*:\s*"tool"\s*,\s*)"([A-Za-z_][\w.\-]*)"(\s*,\s*"'
    r'(?:args|arguments|input|parameters)"\s*:)')


def _repair_misplaced_tool_name(text):
    """`{"action":"tool","shell.exec","args":{…}}` -> the same call with `"tool":"…"`.

    Returns the text unchanged when the malformation is absent, so a caller can
    tell "repaired" from "nothing to repair".
    """
    try:
        return _MISPLACED_NAME_RE.sub(
            lambda m: m.group(1) + '"tool":"' + m.group(2) + '"' + m.group(3),
            str(text or ""), count=1)
    except Exception:  # noqa: BLE001 — a repair must never break the answer path
        return text


#: A rejected reply longer than this is worth naming as LARGE: re-sending it
#: costs a full round-trip of the same bytes (autodebug 20261230-0200, a 28 KB
#: fs.write rejected with no cause named).
LARGE_REPLY_CHARS = 8000


def _name_parse_stop(probe, exc):
    """Name WHY the parser refused a structurally-closed payload.

    The closed-brace checks above catch a truncated call; a payload whose braces
    balance still fails when a string value carries an unescaped quote or a raw
    control character. Both are the model's to fix, so the message says which.
    """
    msg = str(getattr(exc, "msg", "") or "")
    pos = int(getattr(exc, "pos", 0) or 0)
    if "Invalid control character" in msg:
        return ("the parser stops at character %d on a raw control character — a "
                "literal newline or tab inside a string must be written \\n / \\t" % pos)
    if ("Expecting ',' delimiter" in msg or "Unterminated string" in msg
            or "Expecting property name" in msg or "Expecting ':' delimiter" in msg
            or "Invalid \\escape" in msg):
        return ("the parser stops at character %d — usually an unescaped quote "
                "inside a string value, which ends the string early" % pos)
    return "the parser stops at character %d: %s" % (pos, msg or "invalid JSON")


def _json_break(text):
    """Name the JSON malformation the MODEL can fix, or None when it is not JSON.

    Round 73 — measured on the live store: 9 of the 63 bounced replies were an
    action-shaped JSON object the parser could not read, and the generic note told
    the model nothing it could act on. Two shapes recur and are provable from the
    text alone: a trailing comma before a closing brace/bracket, and a payload cut
    off with an unclosed block or list.
    """
    t = str(text or "").strip()
    if not t:
        return None
    probe = t
    if not t.startswith(("{", "[")):
        # a prose prefix before the action ("I have the source base. {…}")
        m = re.search(r"[{\[]", t)
        if not m:
            return None
        probe = t[m.start():]
        if probe.count("}") == 0 and probe.count("]") == 0:
            return None   # prose that merely mentions a brace
    if re.search(r",\s*[}\]]", probe):
        return "a trailing comma before a closing brace or bracket (JSON forbids it)"
    blocks = probe.count("{") - probe.count("}")
    if blocks > 0:
        return "it stops before the JSON is closed (%d block(s) still open)" % blocks
    if probe.count("[") > probe.count("]"):
        return "it stops before the JSON is closed (a list is still open)"
    try:
        json.loads(probe)
    except json.JSONDecodeError as exc:
        return _name_parse_stop(probe, exc)
    except Exception:  # noqa: BLE001 — a probe must never raise
        return None
    return None


def _cut_mark(text, cuts):
    """Append the incompleteness note to a text the transport CUT (round 102).

    `cuts` holds every text this turn saw cut (`finish_reason="repetition"`). A54's
    r102 report (item 2) measured two ways a truncated reply still reached the
    operator unmarked: the model echoed the SAME text back with `stop` (so the
    current reply is not itself a cut), and `turn_reply(longest=True)` picked an
    EARLIER cut over a shorter answer. Equality against every recorded cut covers
    both without guessing: a reply that merely starts with the cut text is a
    different, possibly complete answer and is left alone.
    """
    text = str(text or "")
    if not text or "the transport cut this text" in text:
        return text
    for cut in (cuts or []):
        if cut and text.strip() == cut:
            return text + ("\n\n[harness] the transport cut this text at %d "
                           "characters: the same block appeared four times in a row, "
                           "so it is incomplete." % len(cut))
    return text


def _rejected_reply_note(answer, finish_reason=None):
    """The retry for a reply that is neither valid JSON nor a known dialect.

    It ALWAYS quotes the reply back. The old note ("That JSON was invalid or
    incomplete (it did not parse)") named no text and no malformation, so the model
    repeated the SAME broken shape until the breaker stopped the goal (measured
    2026-11-02, session 777378644e9c). A retry that does not show the offending
    reply cannot fix it.

    Round 73: the reply is now also NAMED — a cut at the model's output limit says
    so and asks for a smaller call, and a JSON break says which one it is. Measured
    on the live store: 63 bounced replies, 62 still rejected, and the generic note
    left the model repeating the shape (54 nudges in one session).
    """
    # 2026-11-29: redact the model's native tool-call markup before quoting it back
    # (`redact_dsml`) — quoting the token re-primes it. A normal JSON reply is not
    # markup, so this is a no-op for the common path.
    snip = redact_dsml(str(answer or "")).strip().replace("\n", " ")
    if snip == REDACTED_DSML:
        # 2026-12-01 (session architect): the reply WAS native tool-call markup, yet it
        # reached HERE instead of the dedicated markup branch above — that branch tests
        # `_looks_like_dsml` (is_dsml), while `redact_dsml` collapses on `is_dsml OR
        # is_tool_markup`, so a tool-markup-not-DSML reply (e.g. `<tool_call><function=…`)
        # slipped through. Quoting the opaque marker ("It was: [the model's native
        # tool-call markup — removed by the harness]") names nothing and the model cannot
        # act on it: 8 such notes in 46 s in one turn, each a full round-trip. Say the
        # truth and the fix, without re-feeding the markup (which re-primes it).
        return ("Your reply used the model's native tool-call markup, which the harness "
                "could not parse into a tool call. Emit ONLY plain JSON: "
                '{"action":"tool","tool":"<tool name>","args":{...}} — no native markup '
                "and no wrapper. Or answer the user in plain prose.")
    out = ["Your reply could not be executed. It was: " + (snip[:300] or "(empty)")]
    out.append("Nothing was executed: that call never ran, so a retry is safe and "
               "no file was written.")
    _total = len(str(answer or ""))
    if _total > LARGE_REPLY_CHARS:
        out.append("The payload is large (%d characters), so re-sending it whole is "
                   "expensive: split the content and write it in chunks (several "
                   "smaller calls, one section per call)." % _total)
    if str(finish_reason or "") == "length":
        out.append('It was CUT at the model\'s output limit — the reply ends before it '
                   'is finished. Send a SMALLER call: split the content and write it in '
                   'parts (one file or one section per call) instead of one huge object.')
    elif str(finish_reason or "") == "repetition":
        # Round 102 (A54 r101 item 2): a cut reply that ALSO failed the action
        # parse fell into the JSON-break branch, whose advice ("emit one complete
        # object") never mentions that the text was truncated — the model retried
        # the same shape. Name the cut.
        out.append('It was CUT on the transport because the same block repeated — the '
                   'reply ends before it is finished. Emit the action again in a few '
                   'lines, without repeating any block.')
    else:
        _break = _json_break(snip)
        if _break:
            out.append("That JSON is not valid: " + _break + ". Emit one complete object.")
        # 2026-12-01 (session architect): the model repeated a DOUBLED `<json>` footer,
        # and the plain quote above never named it — so it kept re-emitting the shape.
        # Count the tags and say exactly what is wrong.
        _opens = len(re.findall(r"<\s*json\b[^>]*>", snip, re.I))
        _closes = len(re.findall(r"</\s*json\s*>", snip, re.I))
        if (_opens or _closes) and _closes != _opens:
            out.append("The `<json>` wrapper is unbalanced: %d opener(s), %d closer(s) "
                       "— put the object in ONE `<json>…</json>` pair (or no wrapper at "
                       "all), with nothing repeated outside it." % (_opens, _closes))
    if _repair_misplaced_tool_name(snip) != snip:
        out.append('You wrote the tool NAME where a KEY belongs: the envelope is '
                   '{"action":"tool","tool":"<name>","args":{...}} — a colon and the '
                   'key "tool" before the name, never "tool","<name>".')
    out.append('Emit either that object, a harness action (todo.write / todo.update / '
               'todo.replan), or plain prose with no JSON at all. Never show JSON to '
               'the user.')
    return "\n".join(out)


#: Consecutive unexecutable replies that end a turn. It is a real safety valve (a
#: model stuck on one shape can loop forever), so it is kept — but it must be the
#: LAST resort, and it must say why it fired.
INVALID_REPLY_CAP = 4


def _after_invalid_reply(streak, selfcheck_left, unfinished, cap=INVALID_REPLY_CAP):
    """What to do after ONE unexecutable reply: 'retry' | 'selfcheck' | 'prose'.

    ONE owner for the reaction, so the three kinds of invalid reply (a stray action
    dict, DSML markup, unparseable JSON) cannot drift.

    A tool-use mistake must NEVER end the turn (operator rule, 2026-11-02: "non deve
    farlo l'harness, deve impedirglielo rimandandogli un prompt"). So the cap does not
    stop: it SWITCHES STRATEGY. Below `cap` the model gets the precise retry; on an
    unfinished turn it may spend one bounded self-check round; after that the harness
    demands PLAIN PROSE, which the loop accepts as the answer — so the turn still ends
    with the model speaking instead of a harness verdict. A model that never complies
    is bounded by the plan budget (`keepgoing`: no_progress / budget), not by a
    reply counter, and the goal stays open and resumable.

    History: this used to return 'stop' and set `_kg_stop_reason = "no_valid_action"`,
    which killed an INCOMPLETE goal after four bad replies while the operator saw three
    bare RETRY messages and no agent turn (session 777378644e9c, 21:54).
    """
    if int(streak or 0) < int(cap):
        return "retry"
    if int(selfcheck_left or 0) > 0 and unfinished:
        return "selfcheck"
    return "prose"


def invalid_reply_cap(cfg=None):
    """I-1 (2026-11-04): the invalid-reply threshold, resolved from CONFIG.

    Priority: the turn's `runtime` block (`cfg`) -> `LONGRUN_INVALID_REPLY_CAP`
    (tests / one-off run, same shape as `LONGRUN_DISPATCH_WAIT`) -> the
    `runtime.invalid_reply_cap` of `config/tools.yaml` -> `DEFAULTS` -> the
    `INVALID_REPLY_CAP` constant, which is now only the fallback.

    It FLOORS at 1: the cap is the point where the harness stops retrying and
    SWITCHES STRATEGY (`_after_invalid_reply`) rather than the point where it
    gives up, so a 0 or a negative value would remove the retry entirely — that
    is not a knob an operator should be able to set by accident.
    """
    def _at_least_one(value):
        num = int(value)
        return num if num > 0 else 1
    try:
        if isinstance(cfg, dict) and cfg.get("invalid_reply_cap") is not None:
            return _at_least_one(cfg["invalid_reply_cap"])
        env = os.environ.get("LONGRUN_INVALID_REPLY_CAP")
        if env not in (None, ""):
            return _at_least_one(env)
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("invalid_reply_cap")
        if got is not None:
            return _at_least_one(got)
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return INVALID_REPLY_CAP


#: Fallback for `blocked_repeat_cap()`, like `INVALID_REPLY_CAP` is for its sibling.
BLOCKED_REPEAT_CAP = 2


def blocked_repeat_cap(cfg=None):
    """How many verbatim re-runs of a FAILED call the harness refuses per turn
    before the chain is forgiven with a visible warning (2026-12-26: past
    the cap the turn is NOT stopped — `blocked_repeat` is abolished as a
    stop reason, like its successful twin).

    Measured 2026-12-18 (session 630119551a60, Refactor Engineer): ONE turn
    emitted 196 `CALL BLOCKED (repeat #N)` nudges over 47 minutes — 195 of them
    after the first one. The I-2 bound (`inject_identical_cap`) could never fire
    on them: the note INTERPOLATES the repeat count (`repeat #94`, `#95`, …), so
    no two copies are byte-identical `(kind, text)`. The chain therefore needs its
    own ceiling, resolved like its siblings: the turn's `runtime` block ->
    `LONGRUN_BLOCKED_REPEAT_CAP` -> `config/tools.yaml` -> DEFAULTS -> this constant.

    It FLOORS at 1: 0 or negative would refuse the FIRST re-run and remove the
    JAG-183 guard entirely — not a knob an operator should set by accident.
    """
    def _at_least_one(value):
        num = int(value)
        return num if num > 0 else 1
    try:
        if isinstance(cfg, dict) and cfg.get("blocked_repeat_cap") is not None:
            return _at_least_one(cfg["blocked_repeat_cap"])
        env = os.environ.get("LONGRUN_BLOCKED_REPEAT_CAP")
        if env not in (None, ""):
            return _at_least_one(env)
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("blocked_repeat_cap")
        if got is not None:
            return _at_least_one(got)
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return BLOCKED_REPEAT_CAP


#: Conversation-health observer modes (Monitoring Layer). Mirrors the after-stage
#: chain: explicit cfg -> `LONGRUN_CONVERSATION_HEALTH` -> `conversation_health_mode`
#: of config/tools.yaml -> this default. `log-only` records one `conversation.health`
#: event when a turn loops or the operator keeps refusing; it never edits the answer
#: and never stops the turn. `off` disables the observer entirely.
CONVERSATION_HEALTH_MODES = ("off", "log-only")
CONVERSATION_HEALTH_DEFAULT = "log-only"


def conversation_health_mode(cfg=None):
    """Resolve the whole-conversation health observer mode (see the constant)."""
    try:
        if isinstance(cfg, dict) and cfg.get("conversation_health_mode") is not None:
            value = str(cfg["conversation_health_mode"]).strip().lower()
            return value if value in CONVERSATION_HEALTH_MODES else CONVERSATION_HEALTH_DEFAULT
        env = os.environ.get("LONGRUN_CONVERSATION_HEALTH")
        if env not in (None, ""):
            value = str(env).strip().lower()
            return value if value in CONVERSATION_HEALTH_MODES else CONVERSATION_HEALTH_DEFAULT
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("conversation_health_mode")
        if got is not None:
            value = str(got).strip().lower()
            return value if value in CONVERSATION_HEALTH_MODES else CONVERSATION_HEALTH_DEFAULT
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return CONVERSATION_HEALTH_DEFAULT


def conversation_health_report(events, mode=None):
    """The Monitoring-Layer verdict for one turn, or None when off/quiet. Pure.

    `events` is this turn's [{tool, status}] (status: ok|error|denied|blocked|
    pending|expired). Returns `conversation_health.judge`'s verdict ONLY when it
    flags a loop or frustration, else None. No I/O, so the wiring is testable —
    the caller publishes whatever this returns as a `conversation.health` event.
    """
    mode = mode if mode in CONVERSATION_HEALTH_MODES else conversation_health_mode()
    if mode == "off" or not events:
        return None
    from longrun.harness import conversation_health as _ch
    verdict = _ch.judge(events)
    if verdict.get("loop") or verdict.get("frustration"):
        return verdict
    return None


#: Fallback for `repeat_success_cap()`, like `BLOCKED_REPEAT_CAP` is for its sibling.
REPEAT_SUCCESS_CAP = 3


def repeat_success_cap(cfg=None):
    """How many verbatim re-runs of a SUCCESSFUL call with a byte-identical
    observation one turn tolerates before the call is answered from the
    recorded result instead of being re-executed. (Until 2026-12-26 this
    chain went on to STOP the turn `same_call_repeat` past the blocked cap;
    the operator abolished that stop after the third recurrence — a
    successful repeat is now forgiven past the cap, warned visibly and
    recorded as `repeat.answered`; only the content-blind budgets bound
    the turn.)

    Measured 2026-12-20 (session `architect`, turn de10abd9 — the second loop
    that day): 31 identical `fs.read` calls (`max_bytes=200` on a 557,902-byte
    file), 30 "YOU ARE STUCK" nudges injected and ignored, operator abort.
    The JAG-183 hard guard refuses only a FAILED call's re-run, by design: a
    successful repeat can be legitimate polling. What bounded the successful
    chain was the soft nudge alone, and a nudge has no ceiling — the failed
    chain got its ceiling on 2026-12-18 for exactly that reason, and this is
    its twin. Resolved like its siblings: the turn's `runtime` block ->
    `LONGRUN_REPEAT_SUCCESS_CAP` -> `config/tools.yaml` -> DEFAULTS -> this
    constant. It FLOORS at 1: 0 or negative would stop the FIRST repeat and
    break legitimate re-reads — not a knob an operator should set by accident.
    A repeat counts only when the observation is identical modulo volatile
    dressing (`_obs_identity`: ages/timestamps/ids masked), so polling whose
    result materially keeps changing resets the counter and can never trip
    this stop — but a listing that differs only in its age/run-id fields
    repeats, which is what burned 87 rounds on 2026-12-25.
    """
    def _at_least_one(value):
        num = int(value)
        return num if num > 0 else 1
    try:
        if isinstance(cfg, dict) and cfg.get("repeat_success_cap") is not None:
            return _at_least_one(cfg["repeat_success_cap"])
        env = os.environ.get("LONGRUN_REPEAT_SUCCESS_CAP")
        if env not in (None, ""):
            return _at_least_one(env)
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("repeat_success_cap")
        if got is not None:
            return _at_least_one(got)
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return REPEAT_SUCCESS_CAP


#: Fallback for `repeat_progress_window()`, like `REPEAT_SUCCESS_CAP`.
REPEAT_PROGRESS_WINDOW = 3


def repeat_progress_window(cfg=None):
    """How many DISTINCT progressing calls (a call whose observation is a
    NEW fact for its hash) a turn must produce since a repeated call's blocked
    chain began before that chain is forgiven instead of stopping the turn.

    The logical flaw this closes (2026-12-25, session `architect`): the
    successful-repeat stop judged ONE call in isolation — same call, identical
    masked observation, past the caps → turn dead — while the TURN around it
    was producing new facts (git inspection, reads, delegation attempts) and
    the repeated call was a coordinator's status check (`agent.list` blocked
    8x in saved sessions 2026-12-22..25, the 10:45 turn stopped mid-delegation
    at round 12). Repetition is a loop only when NOTHING progresses: a stop
    now requires the blocked chain past `blocked_repeat_cap` AND fewer than
    this many distinct new-fact calls since the chain began. A single
    progressing sibling re-polled (its hash enters the fact set once) can
    never reach the window, so the interleaved-evasion pins (0e22, d093)
    keep their stop. Resolved like its siblings: runtime block ->
    `LONGRUN_REPEAT_PROGRESS_WINDOW` -> config/tools.yaml -> DEFAULTS ->
    this constant. FLOORS at 1.
    """
    def _at_least_one(value):
        num = int(value)
        return num if num > 0 else 1
    try:
        if isinstance(cfg, dict) and cfg.get("repeat_progress_window") is not None:
            return _at_least_one(cfg["repeat_progress_window"])
        env = os.environ.get("LONGRUN_REPEAT_PROGRESS_WINDOW")
        if env not in (None, ""):
            return _at_least_one(env)
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("repeat_progress_window")
        if got is not None:
            return _at_least_one(got)
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return REPEAT_PROGRESS_WINDOW


#: Fallback for `repeat_probe_progress()`, like `REPEAT_SUCCESS_CAP`.
REPEAT_PROBE_PROGRESS = 3


def repeat_probe_progress(cfg=None):
    """How many DISTINCT new-fact calls a turn must produce since a
    read-only call was first refused before ONE probe re-execution of it is
    allowed. A refused status/list/read call freezes the model's view of a
    world that changes OUTSIDE the turn (an agent finishes, a file is edited
    by a sibling): without a probe the guard could never learn the state
    changed. One probe per this many new facts bounds the cost; an identical
    probe observation re-arms the wait, a changed one resets the chain (the
    ordinary progress path). Resolved like its siblings: runtime block ->
    `LONGRUN_REPEAT_PROBE_PROGRESS` -> config/tools.yaml -> DEFAULTS ->
    this constant. FLOORS at 1.
    """
    def _at_least_one(value):
        num = int(value)
        return num if num > 0 else 1
    try:
        if isinstance(cfg, dict) and cfg.get("repeat_probe_progress") is not None:
            return _at_least_one(cfg["repeat_probe_progress"])
        env = os.environ.get("LONGRUN_REPEAT_PROBE_PROGRESS")
        if env not in (None, ""):
            return _at_least_one(env)
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("repeat_probe_progress")
        if got is not None:
            return _at_least_one(got)
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return REPEAT_PROBE_PROGRESS


#: Tools whose verbatim repeat can never duplicate a side effect. A refused
#: re-issue of one of these is answered with the CACHED observation (the
#: model already holds those bytes) plus the steer, and a probe re-execution
#: is re-admitted after `repeat_probe_progress` new facts. Operators may
#: ADD names via the `repeat_readonly_tools` config list; the default set
#: is code because a wrong entry here only weakens a steer, never a write.
REPEAT_READONLY_TOOLS = frozenset({
    "fs.read", "agent.list", "agent.get", "sessions.list", "sessions.peek",
    "sessions.read", "sessions.lifecycle", "job.list", "job.get",
    "memory.search", "memory.read", "skills.list", "skills.read",
    "self.status", "self.tools",
})


def repeat_readonly_tools(cfg=None):
    """The read-only tool set for the successful-repeat guard (see above)."""
    tools = set(REPEAT_READONLY_TOOLS)
    try:
        extra = None
        if isinstance(cfg, dict):
            extra = cfg.get("repeat_readonly_tools")
        if extra is None:
            from longrun.plan import keepgoing as _kgcfg
            extra = (_kgcfg.cfg() or {}).get("repeat_readonly_tools")
        if isinstance(extra, (list, tuple)):
            tools.update(str(t) for t in extra if str(t).strip())
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return tools


#: Tools whose successful verbatim repeat is IDEMPOTENT by construction: the
#: re-issue, when nothing changed, returns the SAME outcome (a no-op receipt)
#: instead of duplicating an effect. For these, ONE identical-observation
#: re-issue already proves the outcome is stable, so further verbatim
#: repeats are answered from the RECORDED RECEIPT (the observation the call
#: already returned) instead of being re-executed — the write twin of the
#: read-only cache above. Receipt answers feed the SAME blocked chain and
#: progress gate as any refusal: with progress around them the chain is
#: forgiven, in a no-progress turn the stop still fires. Operators may ADD
#: names via the `repeat_receipt_tools` config list; a wrong entry here can
#: only turn a re-execution into a receipt answer for a call whose outcome
#: was already proven identical once — never into a lost write, because the
#: first re-issue DID execute.
#: 2026-12-25 (session architect, 12:54): `evolve.commit` on a clean
#: worktree returned the bare noop receipt `{"noop": true, "commit":
#: "341262ef"}` and was RE-EXECUTED verbatim 4 times while the model
#: announced the merge it could not emit natively; the turn died
#: `same_call_repeat` having never merged.
REPEAT_RECEIPT_TOOLS = frozenset({
    "evolve.commit", "sessions.send",
})


def repeat_receipt_tools(cfg=None):
    """The idempotent-write set for the successful-repeat guard (see above)."""
    tools = set(REPEAT_RECEIPT_TOOLS)
    try:
        extra = None
        if isinstance(cfg, dict):
            extra = cfg.get("repeat_receipt_tools")
        if extra is None:
            from longrun.plan import keepgoing as _kgcfg
            extra = (_kgcfg.cfg() or {}).get("repeat_receipt_tools")
        if isinstance(extra, (list, tuple)):
            tools.update(str(t) for t in extra if str(t).strip())
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return tools


#: MINTING tools (`*.create`): each successful execution creates a NEW object
#: with a FRESH id, so its observation never repeats verbatim and the
#: identical-observation guard above can never fire (measured 2026-12-28:
#: `job.create` re-issued ~12x minted J24-J33 until the open-job cap stopped
#: it as a side effect). A verbatim re-issue of a minting call in the same
#: turn is therefore answered from its RECORDED result (receipt on success,
#: exact failure on failure) WITHOUT executing again — a repeated create
#: must never mint a second object. A different args hash is a different
#: intent and proceeds. Operators may ADD names via the `repeat_mint_tools`
#: config list.
REPEAT_MINT_TOOLS = frozenset({
    "agent.create", "evolve.create", "job.create", "routine.create",
    "session.create", "team.create",
})


def repeat_mint_tools(cfg=None):
    """The minting-tool set for the repeat circuit breaker (see above)."""
    tools = set(REPEAT_MINT_TOOLS)
    try:
        extra = None
        if isinstance(cfg, dict):
            extra = cfg.get("repeat_mint_tools")
        if extra is None:
            from longrun.plan import keepgoing as _kgcfg
            extra = (_kgcfg.cfg() or {}).get("repeat_mint_tools")
        if isinstance(extra, (list, tuple)):
            tools.update(str(t) for t in extra if str(t).strip())
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return tools


def _is_mint_tool(tool, mint_set):
    """True when `tool` (canonical or wire `ns__verb` form) is a minting tool."""
    t = str(tool or "")
    return t in (mint_set or ()) or t.replace("__", ".") in (mint_set or ())


#: Fallback for `failed_repeat_cap()`, like `REPEAT_SUCCESS_CAP` is for its sibling.
FAILED_REPEAT_CAP = 3


def failed_repeat_cap(cfg=None):
    """How many times ONE tool may fail with the SAME error signature in a
    turn before the chain is forgiven with a visible warning.

    (Until 2026-12-26 this cap stopped the turn as `failed_repeat`; the
    operator abolished every repeat-guard stop — success or failure — so
    past the cap the count restarts, the crossing is recorded, and the
    turn continues under the content-blind budgets.)

    Measured 2026-12-21 (session 76c7c41238a9, ASKME): the model emitted
    `job.create` 29 times with only an `aim` (each aim text slightly
    different: "dummy ignore", "dummy ignore routing", …) and no `agents` —
    the SAME semantic error every time. The JAG-183 guard could never fire:
    it matches only the immediately-last FAILED call hash, every dummy aim
    changed the hash, and interleaved successes cleared it. The verbatim
    chain has its ceiling (`blocked_repeat_cap`) and the successful chain
    has its (`repeat_success_cap`); this is the third sibling, keyed by
    (tool, error signature) instead of the call hash, so varying args do
    not reset it and a different tool or a different error never feeds it.
    Resolved like its siblings: the turn's `runtime` block ->
    `LONGRUN_FAILED_REPEAT_CAP` -> `config/tools.yaml` -> DEFAULTS -> this
    constant. It FLOORS at 1.
    """
    def _at_least_one(value):
        num = int(value)
        return num if num > 0 else 1
    try:
        if isinstance(cfg, dict) and cfg.get("failed_repeat_cap") is not None:
            return _at_least_one(cfg["failed_repeat_cap"])
        env = os.environ.get("LONGRUN_FAILED_REPEAT_CAP")
        if env not in (None, ""):
            return _at_least_one(env)
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("failed_repeat_cap")
        if got is not None:
            return _at_least_one(got)
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return FAILED_REPEAT_CAP


def failure_signature(tool, sub, obs):
    """The error signature a failed call is counted under, per turn.

    The structured failure record wins (`failure.kind/phase/error_type`,
    e.g. semantic/handler/semantic for a contract refusal); otherwise the
    first line of the error text, whitespace-collapsed. Args are NOT part
    of the signature — that is the point: the 2026-12-21 chain varied its
    args on every retry while the error never changed.
    """
    err = ""
    if isinstance(sub, dict):
        err = str(sub.get("error") or "")
    if not err:
        err = str(obs or "")
    head = " ".join(err.split("\n", 1)[0].split())[:160]
    # Numbers in the headline are almost always the VARYING ARG echoed back
    # ("job not found: J990" vs "J991" — measured live 2026-12-22 in
    # muse-failedrepeat-verify3, where eight identical-class failures all
    # counted separately). Canonicalise digit runs away: the signature is
    # the error's SHAPE, not its payload.
    head = re.sub(r"\d+", "#", head)
    if isinstance(sub, dict):
        f = sub.get("failure")
        if isinstance(f, dict) and (f.get("kind") or f.get("error_type")):
            # The structured record alone is too coarse: its error_type is
            # just "semantic" for EVERY handler refusal of a tool (measured
            # live 2026-12-22: a duplicate-refusal and an agents-required
            # refusal shared one signature). The error headline rides
            # along so distinct refusals stay distinct signatures, while
            # the same refusal under different args stays one.
            return "%s|%s/%s/%s|%s" % (tool, f.get("kind") or "",
                                       f.get("phase") or "",
                                       f.get("error_type") or "", head)
    return "%s|%s" % (tool, head)


def _autodebug_clean(value):
    """One-line register text: strip newlines/control chars (J123.1).

    Interpolated tool/path/signature/session values are model-controlled;
    a raw newline could forge frontmatter fields (status/occurrences) in
    the entry, so every interpolated value passes through here first.
    """
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or "")).strip()


def _register_autodebug_crossing(sess_id, slug, occurrences, headline,
                                 symptom, evidence, impact, cause, fix_dir,
                                 context, bump_to=None, failure_mode=None):
    """Create-or-bump ONE OPEN autodebug entry for a repeat/read-loop crossing.

    Protocol: skills/core/autodebug (one concise file per problem, dedup by
    scanning the register first — an OPEN entry for the same slug gets its
    occurrences bumped instead of a duplicate file). `bump_to` raises the
    occurrence count to at least that value (the failed-repeat lane, whose
    count is the in-turn repeat count) — never downgrades a higher recorded
    count (J123.1); None increments the recorded count by one per crossing.
    `failure_mode` is the structured MAST-style failure mode the caller KNOWS
    (the enum lives in `harness/checks/autodebug_register.FAILURE_MODES`): the
    entry is stamped `failure_mode:` + `failure_mode_source: deterministic`, so
    the register can be counted by failure mode (the janitor refines it later).
    Best-effort by design: a register write must never break a turn, so
    every failure here is swallowed and None is returned.
    """
    sess_id = _autodebug_clean(sess_id) or "unknown"
    slug = _autodebug_clean(slug)
    headline = _autodebug_clean(headline)
    symptom = _autodebug_clean(symptom)
    evidence = _autodebug_clean(evidence)
    impact = _autodebug_clean(impact)
    cause = _autodebug_clean(cause)
    fix_dir = _autodebug_clean(fix_dir)
    context = _autodebug_clean(context)
    mode = _autodebug_clean(failure_mode) or "unknown"
    try:
        from longrun.harness.checks.autodebug_register import FAILURE_MODES as _FM
        if mode not in _FM:
            mode = "other"
    except Exception:  # noqa: BLE001 — fail closed against the known enum
        if mode not in ("step_repetition", "reasoning_action_mismatch",
                        "unaware_of_termination", "premature_verification",
                        "incomplete_verification", "incorrect_verification",
                        "tool_error", "environment", "other", "unknown"):
            mode = "other"
    # Class guard (autodebug janitor 2027-01-02): an acceptance-test process
    # must NEVER write the operator's live register. Measured: pin b4f7e87b027e
    # never isolated LONGRUN_DATA_HOME, so its crossings bumped the real
    # ~/.longrun/autodebug entries (t-b/t-c) on every direct run. Refuse when
    # this process looks like a test (argv0 under tests/) AND the data home is
    # not isolated (HOME_SOURCE platform/config AND HOME_DIR still the platform
    # home). Env-isolated tests and pins that patch HOME_DIR to a temp dir keep
    # the byte-identical write path below.
    try:
        from longrun.util import paths as _paths
        _argv0 = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
        _argv0_norm = _argv0.replace(os.sep, "/")
        _is_test_process = ("/tests/" in _argv0_norm
                            or "PYTEST_CURRENT_TEST" in os.environ
                            or "pytest" in sys.modules)
        _home_source = getattr(_paths, "HOME_SOURCE", "platform")
        _home_is_platform = (
            os.path.realpath(str(getattr(_paths, "HOME_DIR", "")))
            == os.path.realpath(str(_paths.platform_home())))
        if _is_test_process and _home_source in ("platform", "config") and _home_is_platform:
            logging.getLogger(__name__).warning(
                "autodebug register write REFUSED for test process %s: "
                "data home %s is not isolated (set LONGRUN_DATA_HOME to a temp dir)",
                _argv0, _paths.HOME_DIR)
            return None
    except Exception:  # noqa: BLE001 — the guard must never break a turn
        pass
    try:
        import time as _time
        from longrun.util import paths as _paths
        reg = os.path.join(str(_paths.HOME_DIR), "autodebug")
        os.makedirs(reg, exist_ok=True)
        now = _time.strftime("%Y-%m-%d %H:%M", _time.localtime())
        stamp = _time.strftime("%Y%m%d-%H%M", _time.localtime())
        for name in sorted(os.listdir(reg)):
            if slug in name and "--FIXED" not in name and "--OBSOLETE" not in name:
                path = os.path.join(reg, name)
                with open(path, encoding="utf-8") as fh:
                    body = fh.read()
                if bump_to is not None:
                    _m = re.search(r"occurrences: (\d+)", body)
                    _occ = max(int(_m.group(1)) if _m else 0, int(bump_to))
                else:
                    _m = re.search(r"occurrences: (\d+)", body)
                    _occ = (int(_m.group(1)) if _m else 0) + 1
                body = re.sub(r"occurrences: \d+",
                              "occurrences: %d" % _occ, body, count=1)
                body = re.sub(r"last_seen: .*",
                              "last_seen: %s" % now, body, count=1)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(body)
                return path
        # 2026-12-31 (autodebug round 2, session bfd5e48fdc50): a slug that was
        # CLOSED and is now minted AGAIN is a repeat, not a new problem —
        # autodebug's own protocol says so. The loop above skips a closed entry,
        # so the crossing used to arrive as a brand-new OPEN file with no link
        # back to the fix it outlived (live: the 17:27 crossings re-minted the
        # exact slugs closed at 17:19, and the janitor had to re-triage 7 files
        # it had already disposed of). Declare the link instead: `repeat_of:` plus
        # a body that opens with `REGRESSION of <id>`.
        repeat_of = ""
        for name in sorted(os.listdir(reg)):
            if slug in name and ("--FIXED" in name or "--OBSOLETE" in name):
                try:
                    with open(os.path.join(reg, name), encoding="utf-8") as fh:
                        _m = re.search(r"^id:\s*(\S+)", fh.read(), re.M)
                    repeat_of = (_m.group(1) if _m else name) or name
                except Exception:  # noqa: BLE001 — a closed entry is only a hint
                    repeat_of = name
        path = os.path.join(reg, "%s-%s-%s.md" % (stamp, sess_id, slug))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(
                "---\n"
                "id: %s-%s-%s\n"
                "found_at: %s\n"
                "last_seen: %s\n"
                "session: %s\n"
                "task_context: %s\n"
                "category: harness\n"
                "severity: medium\n"
                "failure_mode: %s\n"
                "failure_mode_source: deterministic\n"
                "status: open\n"
                "occurrences: %d\n"
                "%s"
                "---\n"
                "# %s%s\n"
                "## Symptom\n%s\n"
                "## Evidence\n%s\n"
                "## Impact\n%s\n"
                "## Suspected cause\n%s\n"
                "## Fix direction\n%s\n"
                % (stamp, sess_id, slug, now, now, sess_id, context, mode,
                   occurrences,
                   ("repeat_of: %s\n" % repeat_of) if repeat_of else "",
                   ("REGRESSION of %s — " % repeat_of) if repeat_of else "",
                   headline, symptom, evidence, impact,
                   cause, fix_dir))
        return path
    except Exception:  # noqa: BLE001 — registering must never break a turn
        return None


#: Public door for cross-module callers (today: inflight's resume-exhaustion
#: guard) — the register protocol lives in `_register_autodebug_crossing`;
#: other modules file through this name, never the private one.
register_autodebug_crossing = _register_autodebug_crossing


def _register_failed_repeat_autodebug(sess_id, tool, signature, count):
    """Write the autodebug entry the `failed_repeat` stop promises."""
    import hashlib
    slug = "failed-repeat-" + hashlib.md5(
        signature.encode("utf-8")).hexdigest()[:8]
    return _register_autodebug_crossing(
        sess_id, slug, count,
        "Tool `%s` failed %d times with the same error in one turn"
        % (tool, count),
        "The failed_repeat cap was reached: the model kept "
        "re-issuing a failing call whose error never changed; "
        "the chain was forgiven with a visible warning carrying "
        "the recorded exact failure, and the turn continued.",
        "signature: %s" % signature,
        "The crossing is recorded so a misleading error text "
        "can be fixed at the tool; the turn itself is bounded by "
        "the step budget, not by this cap.",
        "Model-side degradation or a tool contract the model "
        "cannot satisfy from its context.",
        "Inspect the session; if the error text misleads, fix the "
        "tool's error/contract, not the cap.",
        "failed_repeat cap reached; the chain was forgiven with a "
        "visible warning and the turn was NOT stopped "
        "(2026-12-26 contract)",
        bump_to=count, failure_mode="tool_error")


def register_unreported_failures(sess_id, rec):
    """File the turn's UNREPORTED tool failures — a forgetful close loses nothing.

    2026-12-31 (operator mandate): `plan.remains_reconcile.reconcile` proves, at
    turn close, which harness-observed failures the agent's closing block did NOT
    name — including a MISSING closing block while failures occurred (the loop's
    own blind spot). One OPEN register entry per session is created-or-bumped
    (dedup by slug), the class the janitor already consumes; the register FORMAT
    and the janitor's read are deliberately unchanged. Best-effort: a register
    write never breaks a turn.
    """
    rec = rec if isinstance(rec, dict) else {}
    missing = rec.get("missing") or []
    if not missing:
        return None
    import hashlib
    tools = ",".join(sorted({str(f.get("tool") or "?") for f in missing}))
    slug = "unreported-tool-failures-" + hashlib.md5(
        str(sess_id or "unknown").encode("utf-8")).hexdigest()[:8]
    lines = ["- %s: %s" % (str(f.get("tool") or "?"), str(f.get("error") or "")[:160])
             for f in missing[:12]]
    return _register_autodebug_crossing(
        sess_id, slug, len(missing),
        "Turn closed without reporting %d harness-observed tool failure(s)"
        % len(missing),
        "The harness journaled failed tool calls this turn, but the agent's "
        "closing REMAINS did not name them%s. A closing block that forgets a "
        "failure must not make the self-repair loop lose it."
        % (" and NO closing REMAINS block was present"
           if rec.get("blind_spot") else ""),
        "\n".join(lines),
        "An observed failure the close omits is invisible to the REMAINS loop "
        "and the autodebug feedback, so the self-repair input silently drops it.",
        "The agent's closing block omitted a failure it actually hit (or the "
        "REMAINS heading was missing/unparseable).",
        "Read the session's journal (tool.result ok=false) for the exact calls; "
        "fix the tool or the reporting duty it exposes.",
        "tools: %s" % tools, failure_mode="incomplete_verification")


def _register_repeat_autodebug(sess_id, tool, repeats, lane, signature=None):
    """Register a forgiven SUCCESSFUL-repeat crossing (J55.1).

    Twin of the failed lane: until 2026-12-26 these crossings only left a
    `repeat.answered` event and depended on the model filing the register
    entry by hand — the prompt-only duty that was violated that day. One
    OPEN entry per signature slug (tool+lane+path when known, else the
    tool); occurrences carry the in-turn repeat count, like the failed lane.
    """
    import hashlib
    sig = signature or "%s|%s" % (tool, lane)
    slug = "successful-repeat-" + hashlib.md5(
        str(sig).encode("utf-8")).hexdigest()[:8]
    return _register_autodebug_crossing(
        sess_id, slug, int(repeats or 1),
        "Tool `%s` succeeded but was repeated past the repeat cap "
        "in one turn" % tool,
        "A successful call kept being re-issued with an identical "
        "result past the blocked cap; the chain was forgiven, "
        "answered from the recorded result with a visible warning, "
        "and the turn was NOT stopped (2026-12-26 contract).",
        "tool: %s\nlane: %s\nrepeats: %s\nsignature: %s"
        % (tool, lane, repeats, sig),
        "Repeated identical successes burn step budget without new "
        "facts; recording the crossing keeps the class visible to "
        "the janitor round instead of depending on a hand-filed entry.",
        "Model-side loop on a cached/receipt answer, or a result "
        "the model cannot use from its context.",
        "Inspect the session; if the recorded result is not being "
        "used, fix the note/contract, not the cap.",
        "successful-repeat cap reached; the chain was forgiven "
        "with a visible warning and the turn was NOT stopped "
        "(2026-12-26 contract)",
        bump_to=int(repeats or 1), failure_mode="step_repetition")


def _register_read_loop_autodebug(sess_id, path, count):
    """Register a per-path read-loop crossing (J55.1).

    `read_loop.observe` only ever adds a note; this is the mechanical
    register write for the same crossing, one OPEN entry per path slug.
    A zero count registers nothing (J123.1): no crossing happened.
    """
    if not int(count or 0):
        return None
    import hashlib
    norm = os.path.normpath(str(path or ""))
    slug = "read-loop-" + hashlib.md5(norm.encode("utf-8")).hexdigest()[:8]
    return _register_autodebug_crossing(
        sess_id, slug, int(count or 1),
        "Path `%s` was re-read %d times in one turn (read loop)"
        % (norm, int(count or 0)),
        "The same file was re-read past the read-loop limit with "
        "varying windows and no new fact arriving; the harness "
        "added a READ LOOP note and the turn continued.",
        "path: %s\nreads_this_turn: %s" % (norm, count),
        "Re-reading evicted context is the self-induced livelock "
        "shape; recording the crossing keeps it visible to the "
        "janitor round instead of depending on a hand-filed entry.",
        "Rolling-summary eviction, or progress not externalized "
        "outside the context.",
        "Externalize progress (task list / notes) instead of "
        "re-deriving it; inspect the session if it recurs.",
        "read-loop limit reached for one path; a note was added "
        "and the turn was NOT stopped",
        bump_to=int(count or 1), failure_mode="step_repetition")


#: I-2: how many times the SAME `(kind, text)` may reach the model in one turn.
#: Kept as the fallback for `inject_identical_cap()`, like its sibling constant.
INJECT_IDENTICAL_CAP = 1


def inject_repeat_decision(kind, text, seen, cap=INJECT_IDENTICAL_CAP):
    """I-2 (2026-11-04): is this injection a byte-identical repeat? (mutates `seen`)

    THE ONE FORM OF A BUDGET THAT CANNOT LOSE INFORMATION. Everything measured on
    2026-11-01 was 189 harness turns and 151 kB of injections in one session, but
    only a REPEAT of the exact same `(kind, text)` costs context without telling
    the model anything new — it already holds those bytes. So that is all this
    bounds. A different text, a different kind, the first occurrence, every tool
    observation (its payload is data the model must see) and every `retry` (its job
    is to re-drive a model that produced nothing usable) all pass.

    `0` or a negative `cap` disables the bound — deliberately WITHOUT the floor
    `invalid_reply_cap()` has, because this knob is not a safety valve: turning it
    off restores the old behaviour exactly. A `seen` that is not a dict, and a cap
    that does not parse, both fail OPEN (return False), so a caller bug can only
    ever inject MORE, never less.
    """
    try:
        limit = int(cap)
    except (TypeError, ValueError):
        limit = INJECT_IDENTICAL_CAP
    if limit < 1 or not isinstance(seen, dict):
        return False
    # ee49a1c6ebb0: `retry` is the harness RE-DRIVING the model after a reply it could not
    # use (empty, unparseable, DSML). Suppressing the second copy sent the SAME
    # request again and left the "retry" only in the event log — measured
    # 2026-11-14 (architect): two `retry` injections, one message on the wire.
    # The callers bound retries with their own streak caps, so this never grows.
    if str(kind) in ("observation", "retry"):
        return False
    key = (str(kind), str(text))
    already = int(seen.get(key, 0) or 0)
    if already >= limit:
        return True
    seen[key] = already + 1
    return False


def inject_identical_cap(cfg=None):
    """I-2: the same resolution chain as `invalid_reply_cap`, WITHOUT a floor.

    explicit `runtime` block -> `LONGRUN_INJECT_IDENTICAL_CAP` (tests / one-off
    run) -> `config/tools.yaml` -> `DEFAULTS` -> the constant. A `0` or a negative
    value is returned AS WRITTEN: it means "no bound", which is the documented
    switch-off for this knob.
    """
    try:
        if isinstance(cfg, dict) and cfg.get("inject_identical_cap") is not None:
            return int(cfg["inject_identical_cap"])
        env = os.environ.get("LONGRUN_INJECT_IDENTICAL_CAP")
        if env not in (None, ""):
            return int(env)
        from longrun.plan import keepgoing as _kgcfg
        got = (_kgcfg.cfg() or {}).get("inject_identical_cap")
        if got is not None:
            return int(got)
    except Exception:  # noqa: BLE001 — a config read must never break a turn
        pass
    return INJECT_IDENTICAL_CAP


def _phase(on_event, sid, phase, **kw):
    """Publish the turn's CURRENT phase: what the harness is waiting for.

    A long model wait is indistinguishable from a hung turn from the outside: a local
    38 GB model can spend minutes being loaded/swapped by the router while the GPU sits
    idle, and the operator — who can see that — read the running dot as a lie
    (2026-11-02: "perche' l'icona di running rimane attiva se non sta girando il
    modello?"). The WebUI renders this as "waiting for the model <ref> — 42s".
    """
    try:
        on_event("chat.phase", session=sid, at=round(time.time(), 3), phase=phase, **kw)
    except Exception:  # noqa: BLE001 — a status event must never break a turn
        pass


def _prose_recovery_note(answer, tries=1):
    """The strategy switch: stop trying to call a tool, SAY what happened.

    `tries` is printed so the model can see it is not the first attempt (an identical
    note gets an identical broken reply).
    """
    # 2026-11-29: never echo the model's native tool-call markup back into its own
    # context — quoting it re-primes it (see `redact_dsml`). Show the truth instead.
    snip = redact_dsml(str(answer or "")).strip().replace("\n", " ")
    return ("Your last %d replies could not be executed, so stop trying to call a tool "
            "for a moment and reply in PLAIN PROSE (no JSON, no markup): say what you "
            "were trying to do and what is blocking you. The last reply was: %s\n"
            "If you DO know the call, emit exactly one of "
            '{"action":"tool","tool":"<name>","args":{...}} — and if you are unsure of '
            'the tool NAME, read it first with `self.tools {query:"<words>"}` or '
            '`self.tools {}`.' % (int(tries), snip[:240] or "(empty)"))


#: How much of the operator's ORIGINAL goal text the pinned block carries.
#: 2026-12-08 (operator: "why doesn't it resend the goal message to the context, it
#: may have vanished from context after compactions... compactions shall save the
#: goal also, not compact it, the original goal message, and resend the goal as the
#: final step when saying to continue"). 1500 chars cut a real `/goal` prompt in the
#: middle of its requirements, so the model kept working from a fragment while the
#: summary block held only prose about it. The record already stores up to 8000
#: (`goal.MAX_OBJECTIVE`); the block carries it whole.
GOAL_PIN_CHARS = 8000


def _goal_pin_text(session_id):
    """The operator's ORIGINAL goal, verbatim, for re-sending on EVERY turn.

    Compaction folds older turns into one leading summary block; the goal message
    is a `user` turn and is therefore summarized away with everything else, so a
    long goal survives only as whatever the summarizer chose to keep. The objective
    is the ONE piece of the transcript that must never be compressed — everything
    the harness measures the turn against (plan, evidence, acceptance command,
    judge) is derived from it.

    It rides `state_block` instead, which `user_turn_context` appends to the CURRENT
    user message — the part of the prompt compaction never touches — so it is
    rebuilt byte-identically every turn and cannot be summarized or dropped. One
    copy, one owner, no second store: the text is the goal record's own
    `objective` field.
    """
    try:
        from longrun.plan import goal as goal_mod
        rec = goal_mod.load(session_id) or {}
    except Exception:  # noqa: BLE001 — context must never break a turn
        return ""
    if not rec:
        return ""
    text = str(rec.get("objective") or "").strip()
    if not text:
        return ""
    return ("ORIGINAL GOAL (the operator's own words, unchanged and NOT a summary — "
            "restated on every turn because compaction may have folded the message "
            "that carried it):\n%s" % text[:GOAL_PIN_CHARS])


def _goal_block(session_id):
    """The session GOAL plus the harness's last INDEPENDENT verdict (JAG-3).

    The verdict is a real object — stored on the goal record
    (`data/goals/<session>.json`, field `verification`) and re-read from the backend
    — and the AGENT must be able to read it: the harness checks goal completion
    independently (the acceptance command's exit code, the artefacts a closed step
    cites really existing on disk, and an optional model judge over the objective and
    the artefacts). It is NOT the agent's own justification, so a failed check is
    actionable feedback rather than a badge in the UI. Injected with the task list
    every turn, so it survives compaction like the rest of the harness state.
    """
    if not session_id:
        return ""
    try:
        from longrun.plan import goal as goal_mod
        st = goal_mod.status(session_id) or {}
    except Exception:  # noqa: BLE001 — context must never break a turn
        return ""
    rec = st.get("goal") or {}
    if not rec:
        return ""
    out = ["GOAL (the objective the operator set for this session):",
           # 2026-12-08: full pin length, and labelled PINNED — the operator's
           # complaint was that a long goal reached the model as a 1500-char stub.
           # The `objective:` prefix stays literal: `ed0fc41bb5d0` H8a pins it.
           "- objective: %s  [PINNED — re-sent every turn, never compacted]"
           % str(rec.get("objective") or "")[:GOAL_PIN_CHARS],
           "- status: %s" % (st.get("effective_status") or rec.get("status") or "")]
    v = st.get("verification")
    if v:
        when = ""
        try:
            import time as _time
            when = _time.strftime("%Y-%m-%d %H:%M", _time.localtime(float(v.get("at") or 0)))
        except Exception:  # noqa: BLE001
            when = ""
        out.append(
            "- INDEPENDENT verification by the harness (NOT your own claim) at %s: %s"
            % (when or "?", "VERIFIED" if v.get("verified") else "NOT VERIFIED"))
        if not v.get("verified") and v.get("missing"):
            out.append("  what that check could NOT confirm:")
            _miss_cap = ctx_limits.get("acceptance_missing_items")
            _miss_chars = ctx_limits.get("acceptance_missing_chars")
            for m in list(v.get("missing") or [])[:_miss_cap]:
                out.append("  * %s" % str(m)[:_miss_chars])
            out.append("  Make those checks pass; do not close the goal by restating "
                       "that the work is done.")
    if (st.get("effective_status") or "") == "paused":
        # 2026-11-22 (operator): "when paused simply ignores it and listens the user
        # messages coming and does what the user currently asks". The block still
        # carries the objective (the bar shows it), so it must also say that THIS
        # turn is not the goal's — otherwise a paused goal keeps steering normal turns.
        out.append("- the goal is PAUSED: this is an ORDINARY turn — serve the operator's "
                   "current message and do not pursue the goal until it is resumed.")
    if rec.get("note"):
        out.append("- note: %s" % str(rec.get("note"))[:300])
    return "\n".join(out)


def _document_block(session_id):
    """The plan/spec document attached to this session, as the MODEL must see it.

    The bar above the composer is the OPERATOR's surface (approve / reject / unlock).
    Until 2026-11-16 the model only learned about a document from its own `docs` tool
    result, so after the operator clicked approve and said "act", the next turn had no
    idea whether the plan was approved, rejected or still pending — measured on
    session `1adb50b4a5a9`: bar `proposed`, agent asked to act, no signal in context.
    Rebuilt from the store on EVERY turn, so a decision reaches the next turn with no
    write racing the session file (a chat turn saves the whole dict at its end).
    """
    if not session_id:
        return ""
    try:
        from longrun.plan import docs as docs_mod
        st = docs_mod.status(session_id) or {}
    except Exception:  # noqa: BLE001 — context must never break a turn
        return ""
    active = st.get("active") or {}
    on = bool(st.get("plan_mode"))
    if not active and not on:
        return ""
    out = ["DOCUMENT (the plan/spec file this session carries — the OPERATOR decides it):"]
    if not active:
        out.append("- plan mode is ON with no document: propose one with the `docs` tool "
                   "(action=plan or action=spec); write tools stay blocked until the operator decides.")
        return "\n".join(out)
    kind = str(active.get("kind") or "plan")
    status = str(active.get("status") or "proposed")
    rel = str(active.get("rel_path") or active.get("path") or "")
    out.append("- kind: %s · status: %s · plan mode: %s"
               % (kind, status, "ON" if on else "OFF"))
    if rel:
        out.append("- file: %s" % rel[:400])
    if active.get("stale"):
        out.append("- the recorded file is MISSING on disk: say so, never pretend to act on it.")
    elif status == "approved" and active.get("implement"):
        out.append("- the operator APPROVED it and AUTHORISED the implementation: write tools are "
                   "allowed. Read the file and follow it; it is their decision, not a new plan of yours.")
    elif status == "approved":
        out.append("- the operator APPROVED the document but did NOT authorise the implementation: "
                   "write tools stay blocked. Do not implement it and do not claim it is done; wait "
                   "for the operator's ▶ (or ask them explicitly).")
    elif status == "rejected":
        out.append("- the operator REJECTED it: do NOT implement it. Ask what to change instead.")
    else:
        out.append("- PROPOSED and not decided: write tools are BLOCKED. Never claim the work is "
                   "done; wait for the operator to approve, reject or unlock.")
    return "\n".join(out)


def _reference_block(session_id=None, graph_key=None, max_chars=None):
    """Reference text appended to every user turn: project rules + ROLE.md.

    v657 — both are ALREADY loaded in the system prompt (the `rules` and
    `agent-role` sections); this is the per-turn re-injection the operator
    asked for, so the standing instructions survive compaction and any
    provider-side trimming. The key is the SESSION id (roles are keyed per
    session); the rules come from the rules registry (global + project).
    Both are capped: this block is reference, not a second full copy.
    The two caps live in `config/tools.yaml` -> `context:` (2026-11-05).
    """
    parts = []
    max_chars = int(max_chars) if max_chars is not None else ctx_limits.get("reference_max_chars")
    try:
        from longrun.memory import rules as rules_mod
        # v657: the reference must mirror the system prompt's rules section —
        # same workspace resolution (session folder first, else the global
        # default). Only the session id is known here, so load the session the
        # same way the httpapi system prompt does; any failure falls back to
        # the global workspace, never breaks the turn.
        ws = None
        if session_id:
            try:
                _sess = _server().load_session(session_id) or {}
                ws = rules_mod.resolve_workspace(_sess)
            except Exception:  # noqa: BLE001
                ws = None
        c = rules_mod.collect(ws)
        proj = (c["project"]["text"] or "").strip()
        g = c["global"]
        glob = (g["text"] or "").strip()
        if proj or glob:
            head = ("Reference — standing rules (already loaded in the system "
                    "prompt; re-injected every turn so they survive compaction):")
            body = ""
            if proj:
                body += "\n### Project rules\n" + proj
            if glob:
                # 2026-11-25 (94d1bdc3d0b0 B4, found red): the CAP keeps the HEAD and the
                # operator's `Global_rules.md` is the TAIL of the global text (the
                # harness `AGENTS.md` comes first) — so with AGENTS.md at ~4.7 KB and
                # a 4 000-char cap the safety copy silently dropped the operator's OWN
                # rules every single turn. The user's file is reserved first and the
                # harness default fills what is left.
                user_t = (g.get("user_text") or "").strip()
                agents_t = (g.get("agents_text") or "").strip()
                _hd = "\n### Global rules\n"
                _tail = ("\n\n" + user_t) if user_t else ""
                _note = "\n… [harness AGENTS.md truncated in the reference]"
                _room = max_chars - len(body) - len(_hd) - len(_tail)
                if agents_t and _room > len(_note):
                    if len(agents_t) > _room:
                        agents_t = agents_t[:max(0, _room - len(_note))] + _note
                    body += _hd + agents_t + _tail
                elif user_t:
                    body += _hd + user_t
                else:
                    body += _hd + glob
            if len(body) > max_chars:
                body = body[:max_chars] + "\n… [rules reference truncated — full text in the system prompt]"
            parts.append(head + body)
    except Exception:  # noqa: BLE001 — context must never break a turn
        pass
    try:
        from longrun.orchestrate import roles as roles_mod
        _sess = session_id or graph_key
        role = (roles_mod.read(_sess) or "").strip() if _sess else ""
        if role:
            _role_cap = ctx_limits.get("reference_role_max_chars")
            if len(role) > _role_cap:
                role = role[:_role_cap] + "\n… [role truncated — full text in the system prompt]"
            parts.append("Reference — this agent's ROLE.md (already loaded in "
                         "the system prompt):\n" + role)
    except Exception:  # noqa: BLE001
        pass
    return "\n\n".join(parts)


def state_block(session_id=None, graph_key=None):
    """The live task list + the standing rules/role REFERENCE, in the user turn.

    JAG-276 (cache): this block used to be the LAST section of the SYSTEM prompt.
    Any task-list change therefore invalidated the KV prefix FROM THERE ON — i.e.
    the whole transcript had to be recomputed every turn. Putting it in the LAST
    user message (which changes every turn anyway) keeps the system prompt + the
    committed transcript byte-stable, so llama.cpp reuses the prefix cache. This is
    the Claude-Code pattern. Mirrored by `assemble_turn` and `context_usage`.

    v657: the block also re-injects the project rules + the session's ROLE.md as
    REFERENCE every turn (operator request) — see `_reference_block`.
    """
    return ("Harness state (your persistent task list):\n"
            + context_summary(session_id=session_id, graph_key=graph_key))


def start_run_graph(run_id, goal, session_id=None, model=None, on_event=None,
                    cancel=None):
    """v0.6 — first action of a run: model-generated write_todos → live graph.

    The graph is bound to run_id + session_id and every node lands on the feed as
    a `graph.node.added` event the moment the model emits it. `cancel` (JAG-197)
    makes the planner call abortable.
    """
    try:
        return taskgraph.generate_from_model(run_id, goal, session_id=session_id,
                                             model=model, on_event=on_event,
                                             cancel=cancel)
    except Exception as e:  # noqa: BLE001 — graph must never break the run
        publish("graph.error", run=run_id, error=str(e))
        return taskgraph.ensure(run_id, session_id, goal), []


def finish_run_graph(run_id, session_id, goal, on_event=None, termination=""):
    """Run end — close every still-open node with evidence.

    478783d5c7f3: only a run that COMPLETED may close its open nodes as `done`. A run
    that ended at `max_steps` / crashed (`error`) closes them `cancelled` with
    honest evidence — "run completed" was a fabricated claim for those endings
    (the run record said `termination: max_steps` while the plan said all done).
    """
    try:
        g = taskgraph.load(run_id)
        if not g or not g.get("nodes"):
            return None
        term = str(termination or "").strip()
        if term == "aborted":
            # JAG-462 (letter, now BOTH loops): an operator-aborted run is
            # finalized by NOBODY — its open nodes stay open (a resume expects
            # them), unlike max_steps/error which are closed `cancelled`.
            return None
        if term and term != "completed":
            closed = taskgraph.finalize(g, "run ended at %s — not completed" % term,
                                        status="cancelled")
        else:
            closed = taskgraph.finalize(g, "run %s completed: %s" % (run_id, str(goal)[:200]))
        payload = {"run": run_id, "session": session_id,
                   "nodes": len(g.get("nodes", [])), "closed": len(closed)}
        (on_event or publish)("graph.finalized", **payload)
        return g
    except Exception as e:  # noqa: BLE001
        publish("graph.error", run=run_id, error=str(e))
        return None


def graph_post(run_id, body):
    """POST /api/runs/<id>/graph/nodes — add / cancel / update / complete / replan.

    Returns (payload, error, code). Evidence is mandatory to move a node to done.
    """
    action = str(body.get("action") or "add").lower()
    source = body.get("source", "operator")
    g = taskgraph.load(run_id)
    if g is None:
        # JAG-215: an OPERATOR "add node" on a session that has no graph yet must
        # CREATE it. The WebUI Plan panel's "+" was silently writing to the dead
        # legacy /api/tasks board for a fresh session, so the node vanished.
        # Other actions still require an existing graph.
        if action in ("add", "node"):
            g = taskgraph.ensure(run_id)
        else:
            return None, {"error": "graph not found for run %s" % run_id}, 404
    try:
        if action in ("add", "node"):
            node = taskgraph.add_node(g, body.get("label") or body.get("title"),
                                      deps=body.get("deps"), status=body.get("status", "todo"),
                                      evidence=body.get("evidence"), source=source,
                                      why=body.get("why") or body.get("justification"))
            return node, None, 200
        if action in ("cancel", "remove", "delete"):
            return taskgraph.cancel_node(g, body.get("id")), None, 200
        if action == "complete" or action == "done":
            return taskgraph.complete_node(g, body.get("id"), body.get("label"),
                                           evidence=body.get("evidence"), source=source), None, 200
        if action == "update":
            # bba0f231393d: `reason` must ride along. `update_node` REFUSES `superseded`
            # without a why (taskgraph.py:699-711), so an operator closing a step
            # as "no longer needed" could never do it through the API: the action
            # was accepted, the reason missing, and the call answered 400.
            return taskgraph.update_node(g, body.get("id"), status=body.get("status"),
                                         label=body.get("label"), deps=body.get("deps"),
                                         reason=body.get("reason"),
                                         why=body.get("why") or body.get("justification"),
                                         evidence=body.get("evidence"), source=source), None, 200
        if action == "carry":
            # 551a31620401: bring a step stranded in an OLD plan back into the current one
            # (same node id, deps into the abandoned plan pruned). Without this the
            # only human moves were "delete the plan" or "close it blind".
            return taskgraph.carry_node(g, body.get("id")), None, 200
        if action == "replan":
            added = taskgraph.replan_from_model(g, body.get("note") or body.get("goal"),
                                                body.get("model"))
            # JAG-274: announce on the feed so the WebUI can refresh the Plan panel
            # AND show the replan in the chat. We deliberately do NOT inject a chat
            # turn here (the operator chose "update + show only"): the model already
            # owns replan/continue as its OWN tools (replan_todos + the keepgoing
            # loop), and it picks up the new list on its next turn via `state`.
            try:
                publish("graph.replanned", run=run_id, session=g.get("session_id"),
                        added=[n["id"] for n in added],
                        labels=[n["label"] for n in added],
                        nodes=len(g.get("nodes", [])))
            except Exception:  # noqa: BLE001
                pass
            return {"added": [n["id"] for n in added], "added_labels": [n["label"] for n in added],
                    "nodes": len(g.get("nodes", []))}, None, 200
    except ValueError as e:
        return None, {"error": str(e)}, 400
    except KeyError as e:
        return None, {"error": str(e).strip("'\"")}, 404
    return None, {"error": "unknown action %r" % action}, 400


# 2026-11-05 (operator: "all in config files ... no hardcoding"): every budget
# below is read from `config/tools.yaml` -> `context:` through the ONE resolver
# (`model/context_limits.py`), which keeps the LONGRUN_* env override for tests
# and a DEFAULT only as a fallback. Nothing here is a literal any more.
CHAT_TOOL_MAX_STEPS = ctx_limits.get("chat_tool_steps")
# 2026-12-05: a long turn with NO task list cannot be continued by keepgoing
# (`open_nodes == 0` -> `goal_reached`), so the harness grants ONE plan-first
# round after this many real tool calls instead of closing on an unverified
# answer. Measured live: a research/audit turn used 12 steps, wrote no todos,
# and closed `goal_reached` with "NON ANCORA DIMOSTRATO" as its own answer.
PLAN_FIRST_STEPS = ctx_limits.get("plan_first_steps")
# 2026-12-05: the two WIDTHS of the directives that describe open work — how many
# independent steps the FAN-OUT directive names, and how many open steps the
# continuation brief lists. Config caps, not literals (Settings ▸ Harness ▸ Turn budgets).
FANOUT_MAX_STEPS = ctx_limits.get("fanout_max_steps")
OPEN_TODO_BRIEF_LIMIT = ctx_limits.get("open_todo_brief_limit")
# JAG-84: hard cap on TOTAL loop iterations (bookkeeping + retries included), so
# that making plan/todo actions "free" can never spin the loop forever.
# JAG-164: the iters cap must NOT preempt the continuation loop — with the tool
# budget now refilled per keepgoing round (<= keepgoing_max rounds, default 8)
# the real governors are keepgoing.decide + the wall-clock budget; this is only a
# runaway backstop.
CHAT_TOOL_MAX_ITERS = ctx_limits.get("chat_tool_iters")
# 2026-12-05 (operator: "devo continuamente spronarlo a continuare … si è interrotto
# bruscamente"): how many EXTRA closing rounds a turn gets when the model answers the
# forced "Answer the user now" with another VALID ACTION instead of prose. Measured on
# session `architect` (2026-12-04 22:57:31–53Z): the harness asked for the result, the
# model answered with three successful `fs.edit` calls (still fixing the reported bug),
# every one of them burned one of the three answer attempts, and the turn closed with
# "The turn ended before a final answer: the last message was still an action" — the
# operator had to prod it ("hai risolto?"). An action is WORK, not a failed answer:
# these rounds RUN it and do NOT consume an answer attempt. 0 = the old behaviour.
CHAT_CLOSE_ACTIONS = ctx_limits.get("chat_close_actions")
# 2026-12-07 (session `Git_merger`): how many times the closing WORK allowance is
# RE-ARMED when the verifier has judged the turn INCOMPLETE and the model is STILL
# working. The verifier's CONTINUE re-arm (ee27e87687c1/SH-3) was one-shot: measured live,
# the verifier bounced once, the model spent its closing rounds on the real fix,
# ran out, and the turn was cut mid-edit — leaving "⏸ Stopped while still working …
# Ask me to continue" for work the harness itself had judged unfinished. Each
# re-arm grants another `chat_close_actions` work allowance, bounded by this count
# (0 = the old cut). See the closing loop.
CHAT_MIDWORK_REARMS = ctx_limits.get("chat_midwork_rearms")
# JAG-344: a PLAN-ONLY turn (the job coordinator's decomposition turn). The master
# MAY inspect the workspace and record its own todo plan, but it MUST NOT execute
# the teammates' work: left with the full budget + the keepgoing continuation loop,
# a capable master completed the WHOLE job itself in its planning turn (it wrote the
# deliverable files and "verified" them), bypassing the team. A plan turn is capped
# to a few real tool steps and NEVER continues past them (see `plan_only` below).
PLAN_ONLY_MAX_STEPS = ctx_limits.get("plan_tool_steps")
# JAG-344: the tools a PLAN-ONLY turn may still call — INSPECTION only. Everything
# else (shell, fs.write, fs.edit, subagent, improve, …) is refused, so the master can
# read the workspace and consult a skill to inform its plan but CANNOT execute the
# teammates' work instead of delegating it (the SEVERE "master did the whole job").
PLAN_ONLY_TOOLS = {"fs.read", "skills", "memory", "self"}
# JAG-88 (harness layer L2 — context budgeting): observations above this many
# chars are offloaded to a file instead of being flooded into the context (and
# instead of the old silent 4000-char truncation that LOST the rest).
CHAT_TOOL_OBS_LIMIT = ctx_limits.get("tool_obs_limit")
# JAG-189: how long the chat loop waits for a delegated subagent before giving up
# (the child runs its own bounded agent loop; a chat turn must not hang forever).
SUBAGENT_WAIT = ctx_limits.get("subagent_wait_secs")
# JAG-181: the chat loop feeds the FULL tool output to the harness budgeter
# (offload_observation), which writes it to a file and shows the model a head+tail
# preview. If the tool layer truncated first (tools.observation default 1600) the
# tail was lost forever and the model saw a dead "...[truncated N chars]" marker.
# So the chat path renders observations up to this ceiling, then the harness offload
# bounds the model context while NOTHING is discarded (the file keeps it all).
CHAT_OBS_FULL = ctx_limits.get("render_max")

# JAG-266: every synthetic harness turn (nudge/observation/continue) is tagged so the model
# can tell it apart from the human. The user's steer stays UNTAGGED (it is user intent).
HARNESS_MARK = "[harness] "


def _steer_sender(sender):
    """The CONTENT envelope naming who queued a steer (`""` for the operator).

    2026-01-01: a steer from another session used to keep its identity only on
    the SSE event, so the TEXT the model read (and the transcript row) still
    looked like the operator's own steering. ONE derivation —
    `util.provenance.stamp_sender` — with a trailing newline so the envelope
    reads as a header over the words, never glued to them.
    """
    try:
        from longrun.util import provenance as _prov
        if _prov.is_operator(sender):
            return ""
        return _prov.SENDER_ENVELOPE % _prov.sender_name(sender)
    except Exception:  # noqa: BLE001 — an unstamped steer still carries the words
        return ""


def harness_wrap(content, sender=None):
    """Return the message dict for a harness-injected turn, clearly tagged.

    The mark is added EXACTLY ONCE (idempotent, 2026-12-27). The prefix has ONE
    home — here — so a caller that already passes a `[harness] `-prefixed string
    (a few predate this owner) must NOT double it: the wire, and the chip that
    mirrors the wire verbatim, would read `[harness] [harness] …` and the SPA
    strips only ONE mark (`webui/assets/app/03-pwa.js`), showing the stray second
    one to the operator (observed live 2026-12-27: `⚙ [harness] Auto-diagnostics…`).
    """
    text = str(content)
    if not text.startswith(HARNESS_MARK):
        text = HARNESS_MARK + text
    # 2026-01-01: a harness-injected turn that names its author (the REMAINS
    # re-open, a restart continuation) opens `[harness] from <name>: <words>`,
    # so the MODEL reads who wrote it, not only the transcript meta. The mark
    # stays FIRST, so the SPA still renders a notice and never a YOU bubble.
    if sender is not None:
        try:
            from longrun.util import provenance as _prov
            _name = _prov.sender_name(sender)
            if _name and _name != _prov.OPERATOR_SRC:
                _head = HARNESS_MARK + _prov.HARNESS_ENVELOPE[len(HARNESS_MARK):] % _name
                if not text.startswith(_head):
                    text = _head + text[len(HARNESS_MARK):]
        except Exception:  # noqa: BLE001 — the mark alone still tags the turn
            pass
    return {"role": "user", "content": text}


def _pivot_decide(pivot, dec, open_n, state):
    """JAG-266: a fresh user turn must not FORCE work, but must not silently abandon
    open todos either.

    When the turn opened with open todos ("pivot") and the continuation loop wants to
    keep going, grant exactly ONE 'sync' round: the model is reminded it left N todos
    open and may finish them with evidence OR close each as 'superseded' with a reason.
    After that one round a still-open list stops as `user_pivot` (no forced continuation,
    JAG-189 preserved).
    """
    if not pivot or not dec.get("continue") or open_n <= 0:
        return dec
    if state.get("synced"):
        return {"continue": False, "reason": "user_pivot"}
    state["synced"] = True
    return {"continue": True, "reason": "pivot_sync"}


def _pivot_sync_text(open_n, brief):
    """The one-time reminder injected when a pivot turn left todos open (JAG-266).

    JAG-273: takes the COMPACT open-only brief (id + status + label) instead of the
    full rendered list — the list is already in the `state` section of the same
    prompt, so re-pasting it here was pure duplicated tokens.
    """
    return (
        "You left %d task(s) OPEN in your list. The user's request is the priority and "
        "you do NOT have to finish that work now — and you must NOT force-close it. "
        "Leaving steps OPEN is fine and is the DEFAULT. Do ONE of: (a) finish a step and "
        "mark it 'done' with evidence; (b) ONLY if a step is now PERMANENTLY unneeded, "
        "abandon it as 'superseded' with a SPECIFIC reason (REQUIRED) saying WHY it is no longer "
        'needed ({"action":"todo.update","steps":[{"id":"<node id>","status":"superseded",'
        '"reason":"<why it is no longer needed>"}]) — a reason that reads as still-open is '
        "REJECTED; or (c) rewrite the list with todo.replan. Then answer the "
        "user. Open (full list in 'Harness state' at the end of your message):\n%s" % (open_n, brief)
    )


def _next_stale(prev_stale, prev_hash, cur_hash, worked):
    """JAG-268: advance the 'no progress' counter ONLY for a truly idle round.

    A round that executed at least one tool (`worked`) DID make progress even if the
    todo-list hash did not move — that false positive used to halt a turn while the
    model was verifying its output (shell `FILE_OK` / `STRUCTURE_OK`) without touching
    the list. `stale` counts only a round with NO tool call AND no list change, which
    is the real "model is spinning" case; it stops via keepgoing's no_progress.
    """
    if prev_hash is None or cur_hash != prev_hash or worked:
        return 0
    return prev_stale + 1


# JAG-369: some models (DeepSeek V4 via OpenRouter) answer a tool request with
# their NATIVE tool-call markup instead of the harness' JSON protocol. The marker
# is "DSML" wrapped in full-width vertical bars (U+FF5C); the payload is an
# <invoke name="X"> holding <parameter name="Y">V</parameter> children. The harness
# used to ignore the whole thing and loop forever on "no valid action" (observed on
# the A8 "Master" session: the model re-emitted the same markup every turn). We now
# recognise and parse it, exactly like the near-miss dialects `normalize_action`
# already accepts.
#
# JAG-534: the marker DRIFTS between model builds. Live sessions carry TWO bars
# (<｜｜DSML｜｜ calls>), ONE (<｜DSML｜ calls>), mixed case, stray spaces, and the
# inner tags sometimes lose the marker altogether (<parameter name="code">). An
# exact-string check knew only the double-bar form, so single-bar replies were
# treated as PROSE: the raw markup was shown to the operator as the final answer
# and the turn ended mid-work (session 18c103e0d9a1, 2026-10-23 — "gli agenti
# muoiono"). Detection is therefore a tolerant regex, and the tag regexes below
# accept the marker as OPTIONAL.
_DSML_MARK = DSML_MARK
# `<｜DSML｜ invoke …>` / `<invoke …>` / `<parameter …>`
# 2026-11-21 (live, session 5033e643711a msg 116/283 — A8 "Master"): the model drifts
# AGAIN. It writes a stray `>` right after the marker and/or DOUBLES the marker before
# the tag name (`<|DSML|> invoke name="tool">`, `<|DSML|> <|DSML|> parameter …`), so
# every tag regex failed to see the `<invoke>`/`<parameter>`, `_dsml_action` returned
# None and the harness told the model it had named no runnable tool — a LIE, the reply
# named a real tool (`python.run`). The prefix is now a REPEATED marker run,
# each marker allowed a trailing `>`: `<|DSML| invoke`, `<|DSML|> invoke` and
# `<|DSML|> <|DSML|> parameter` all resolve to the same tag.
_DSML_TAG = r"<\s*(?:(?:" + _DSML_MARK + r")\s*>?\s*)*"
# The same, but ALSO admitting a tag spelled as a CLOSE: the live shape
# (2026-11-04) where closing one parameter and opening the next are the SAME
# tag, so that close carries the next parameter's `name=` attribute.
_DSML_ANY_TAG = r"</?\s*(?:(?:" + _DSML_MARK + r")\s*>?\s*)*"
# The names a model invents for the wrapper itself (never a real tool).
_DSML_WRAPPERS = ("", "tool", "tools", "action", "call", "calls", "tool_call",
                  "tool_calls", "toolcall", "function", "function_call", "invoke",
                  "invocation", "permission")


def _looks_like_dsml(text):
    """True when `text` carries the model's native (DSML) tool-call markup.

    The regex has ONE owner (`textkit.DSML_MARK`): reply selection must ask the
    same question, or a parsed-and-executed call is handed back as the answer.
    """
    return is_dsml(text)


def _dsml_coerce(act):
    """Decode the JSON-typed payloads a model writes as strings (JAG-534).

    The markup only carries a `string="false"` hint most of the time; without it
    `steps` / `todos` / `calls` arrived as raw JSON text and the harness silently
    dropped them (`apply_chat_todos` keeps only a list, `batch_items` the same),
    so a perfectly parsed todo.update did nothing.
    """
    for k in ("steps", "todos", "calls", "tool_calls"):
        v = act.get(k)
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except (TypeError, ValueError):
                continue
            if isinstance(v, (list, dict)):
                act = dict(act)
                act[k] = v
    return act


def _dsml_unwrap_args(args):
    """`<parameter name="args">{…}</parameter>` as the ONLY parameter (JAG-501/526).

    The model copies the JSON protocol's own example, so the real tool arguments
    sit one level down. Applied before AND after naming the tool: the name may be
    a sibling `tool` parameter that the wrapper unwrap consumes.

    2026-11-15 (session `fd98ee64e89f`): the sibling is not hypothetical.
    deepseek-flash emits

        <invoke name="shell.exec">
          <parameter name="args">{"command": "…"}</parameter>
          <parameter name="tool">shell.exec</parameter>
        </invoke>

    so `len(args) == 2` and the old single-key guard refused to unwrap. The
    whole envelope reached the tool as `unknown argument 'args'` /
    `unknown argument 'tool'`, and the model re-sent the same shape.
    """
    inner = args.get("args")
    if isinstance(inner, str):
        try:
            inner = json.loads(inner)
        except Exception:  # noqa: BLE001
            inner = _json_prefix(inner) if inner.lstrip()[:1] in ("{", "[") else inner
    if isinstance(inner, dict) and set(args) <= {"args", "tool"}:
        return dict(inner)
    return args


def _json_prefix(text):
    """Decode the FIRST JSON value in `text`, ignoring trailing junk (JAG-534).

    A live `string="false"` parameter carried a valid object followed by the
    model's stray `"}}`, so `json.loads` raised "Extra data" and the whole call
    was dropped.
    """
    try:
        return json.JSONDecoder().raw_decode(str(text or "").lstrip())[0]
    except (TypeError, ValueError):
        return None


def _looks_like_tool_markup(text):
    """True for the XML-like Hermes tool-call wrapper used by some local models."""
    return is_tool_markup(text)


def _tool_call_envelope_body(text):
    """Inner body of a bare `<tool_call>…</tool_call>` envelope, else None.

    Some models (DeepSeek's own tool-call format, and glm-5.3-flash drifting)
    wrap the call in the `<tool_call>` envelope with NEITHER `<function=>` NOR
    `<arg_key>` inside — a shape `_tool_markup_action` (needs `<function=>`)
    rejects and `_argkv_action` (needs `<arg_value>`) does not own. Live
    2026-12-01 (session c712b83b0f68): the valid
    `<tool_call>{"action":"tool","tool":"fs.read","args":{"path":"hello.txt"}}</tool_call>`
    was not parsed as an action, was stored and shown as the model's final ANSWER,
    then rejected as illegal ("your final answer was REJECTED … TASK LIST still has
    3 open step(s)") — the call was dropped. Unwrapping the envelope routes the
    inner call back through the normal parsers instead of bouncing the turn.
    """
    m = re.search(r"<tool_call\b[^>]*>(.*?)</tool_call\s*>", str(text or ""),
                  re.I | re.S)
    if not m:
        return None
    body = m.group(1).strip()
    return body or None


def _known_tool_name(name):
    """True when `name` is a built-in tool in the live catalogue.

    The bare-name dialect below reads the tool name from markup that sits next to
    the model's prose, so it is accepted ONLY when the catalogue knows it: a stray
    word must never be executed as a tool.

    2026-12-08 (A78): the check used to be `name in TOOL_SCHEMAS`, a table built at
    IMPORT time from the canonical + legacy schemas alone — a PROMOTED tool lives in
    its own map, so measured 26 reachable tools (`grep.search` among them) were
    rejected here while the registry executes them, and a bare-name call to one
    bounced as "not a valid action". `registry.resolved_schema(..., external=False)`
    answers from ONE chain (static, promoted, Matrix) and, by `external=False`,
    still never builds the MCP catalogue or spawns a server on the parse path.
    """
    try:
        from longrun.tools import registry as _reg
        return bool(_reg.resolved_schema(str(name or "").strip(), external=False)[0])
    except Exception:  # noqa: BLE001 — a name check must never break the answer path
        return False


def _decode_wire_tool(name):
    """Map a provider WIRE tool name (`ns__action`) back to the canonical `ns.action`.

    2026-12-03 (session 5033e643711a, "Master"): the native tool API rejects a dot in
    `function.name` (`^[a-zA-Z0-9_-]+$`), so `openai_tools()` sends `fs.read` as
    `fs__read` (`registry._wire_tool_name`). A model that has SEEN that list sometimes
    echoes the wire spelling back in its TEXTUAL JSON — `{"action":"tool","tool":
    "evolve__create",…}` — but the textual parsers only knew the dotted form, so
    every such call bounced as "That was not a valid action" and cost a whole model
    round-trip (the Master burned two on `evolve__create`). Decode the wire form
    the same way the native path does, so both dialects name ONE tool.

    Decoding is CONSERVATIVE: the map first (only names `openai_tools` actually
    emitted), then a structural `ns__action` -> `ns.action` fallback accepted ONLY
    when the live catalogue knows the result — so an MCP `server__tool` name is never
    rewritten, and a hallucinated name is never invented into a real tool.
    """
    n = str(name or "").strip()
    if not n:
        return n
    try:
        from longrun.tools import registry as _reg
        dec = _reg.canonical_tool_name(n)
        if dec != n:
            return dec
    except Exception:  # noqa: BLE001 — a name nicety must never break the answer path
        pass
    if "__" in n and "." not in n:
        ns, _, action = n.partition("__")
        cand = ns + "." + action
        try:
            # 2026-12-08 (A78): the same ONE chain the validator uses, without the
            # MCP catalogue (`external=False`). Measured on 587bca7d: 25 of the 26
            # reachable non-static tools — every promoted tool except `grep.search`,
            # whose wire entry the card builder had already populated — failed this
            # `cand in TOOL_SCHEMAS` test, so a model echoing `graph__plan` or
            # `sysprobe__cpu` in its TEXTUAL json bounced while `fs__read` decoded.
            from longrun.tools import registry as _reg
            if _reg.resolved_schema(cand, external=False)[0]:
                return cand
        except Exception:  # noqa: BLE001
            pass
        # 2026-12-09 (session `architect`, agent A98 screenshot): the model glued
        # the envelope KEY onto the wire name — `tool__shell__exec` for the
        # `shell.exec` it had JUST run, with EMPTY args (it also dropped the
        # payload). Same `tool`-as-namespace family measured 2026-12-08
        # (`tool__write`, `tool__get` — handled by the args-evidence branch when
        # args are present), but here args are `{}` so nothing identifies the tool
        # except the remainder. Strip the envelope key and decode the rest with
        # this same function (it owns the map + structural + dotted branches, so
        # `shell__exec` -> `shell.exec` while `write` stays `write`). Recursion
        # terminates: the remainder is strictly shorter, and anything that does
        # not resolve is returned unchanged below. The empty payload then gets its
        # OWN precise retry from the empty-call gate (`shell.exec REQUIRES
        # command`) instead of today's "unknown tool + go read the registry".
        if ns == "tool":
            try:
                _dec = _decode_wire_tool(action)
                if _dec and _dec != action:
                    return _dec
            except Exception:  # noqa: BLE001
                pass
    if "." in n:
        # 2026-12-13 (pin 05310d847a73): the FULL dotted name wins — `matrix.test`
        # is a real tool and the strip below rewrote it to the bare `test`. Strip
        # a leading segment ONLY when the full name does NOT resolve and the
        # remainder does (the 2026-12-09 `default.git__worktrees` case).
        try:
            from longrun.tools import registry as _reg
            if _reg.resolved_schema(n, external=False)[0]:
                return n
        except Exception:  # noqa: BLE001 — on doubt fall through to the strip
            pass
        # 2026-12-09 (session `architect`, screenshot): the model emitted
        # `default.git__worktrees` (double underscore: an MCP-client-style
        # qualifier it had seen, dotted onto the NATIVE wire spelling) — and the
        # single-underscore variant `default.git_worktrees` on other turns. Both
        # name the real `git.worktrees`, which it had JUST resolved via
        # `self.tools`. The verdict was right (no such tool) and the
        # "Did you mean: git.worktrees ?" guess was right too — yet the model
        # re-emitted the identical bad name, burning THREE round-trips for a call
        # the harness could have run as-is. A leading segment carries no intent when
        # the REMAINDER names the tool: strip it when — and ONLY when — the
        # remainder resolves through the same validator chain as above. Never
        # inventing: `default.flurble` still bounces, and an MCP `server__tool`
        # (no dot) never reaches this branch.
        _rest = n.partition(".")[2]
        if _rest:
            try:
                from longrun.tools import registry as _reg
                for _cand in (_rest, _rest.replace("__", "."),
                              _rest.replace("_", "."),
                              _reg.canonical_tool_name(_rest)):
                    if _cand and _cand != n \
                            and _reg.resolved_schema(_cand, external=False)[0]:
                        return _cand
            except Exception:  # noqa: BLE001
                pass
    return n


def _argkv_action(text):
    """Parse the `<arg_key>K</arg_key><arg_value>V</arg_value>` template dialect.

    Measured 2026-10-31 on the JobBench bookkeeping task (session `cfbf25499a77`):
    glm-5.3-flash emitted its NATIVE tool-call template instead of the harness
    JSON — `<tool_call>action</arg_key><arg_value>tool</arg_value><arg_key>tool
    </arg_key>...` (the first key loses its opening tag). Every such turn was
    "not a valid action", the invalid streak reached its cap, and the turn closed
    with `no_valid_action` and **0 delivered files**: 0/88 where the previous run
    took 10/88. The dialect carries the full call, so parse it instead of
    dropping it.
    """
    t = str(text or "")
    if "<arg_value>" not in t:
        return None
    pairs = re.findall(r"([A-Za-z_][\w.]*)\s*</arg_key>\s*<arg_value>(.*?)</arg_value>",
                       t, re.S)
    if not pairs:
        return None
    data = {}
    for key, raw in pairs:
        val = raw.strip()
        try:
            data[key] = json.loads(val)
        except (TypeError, ValueError):
            data[key] = val
    if data.get("action") == "tool" and isinstance(data.get("tool"), str):
        args = data.get("args")
        return {"action": "tool", "tool": data["tool"].strip(),
                "args": args if isinstance(args, dict) else {}}
    # Live 2026-11-14 (session b7329cccf94c): glm-5.3-flash dropped the `action`
    # pair entirely and wrote its name bare after `<tool_call>` — `<tool_call>action`
    # then `<arg_key>tool</arg_key><arg_value>fs.read</arg_value>` + `args`. The
    # pairs carry `tool`+`args` with NO `action` key, so every call was rejected
    # ("Your reply could not be executed", ~25 retries) and the turn ended on
    # `budget` with 5 of its 8 steps open. A `tool` pair IS the call.
    if "action" not in data and isinstance(data.get("tool"), str) and data["tool"].strip():
        args = data.get("args")
        return {"action": "tool", "tool": data["tool"].strip(),
                "args": args if isinstance(args, dict) else {}}
    if isinstance(data.get("action"), str) and data["action"].strip():
        return data
    # 2026-11-18 round 72 (session b7329cccf94c — 52 of the 63 bounced replies in
    # the live store): the native template with the tool NAME bare after
    # `<tool_call>` and the arguments as the only surviving pair —
    #   <tool_call>shell.exec<arg_key>args</arg_key><arg_value>{…}</arg_value></tool_call>
    # The `tool` pair lost its opening tag, so `data` holds `args` and nothing else,
    # every call was rejected, and one session burned 54 nudges on the same shape.
    # The name is exact; it is accepted only when the live catalogue knows it.
    if "action" not in data and not isinstance(data.get("tool"), str):
        m = re.search(r"<tool_call>\s*([A-Za-z_][\w.\-]*)\s*(?:</arg_value>|</arg_key>)?", t)
        # ONE call only: the pairs of a two-call reply would merge into one arg
        # object, and guessing which call they belong to is worse than a bounce.
        if m and t.count("<tool_call>") == 1 \
                and (_known_tool_name(m.group(1)) or m.group(1) in HARNESS_ACTION_NAMES):
            raw = data.get("args")
            if isinstance(raw, str):
                raw = _json_prefix(raw)
            args = raw if isinstance(raw, dict) else \
                {k: v for k, v in data.items() if k != "args"}
            return {"action": "tool", "tool": m.group(1).strip(), "args": args or {}}
    return None


#: The opening of a JSON tool call, wherever it sits in a message: the classifier
#: (`looks_like_json_action`) and the reply selection (`_reply_prose_before_call`)
#: must agree on what "a call" looks like, so the pattern lives in ONE place.
_TAIL_CALL_RE = re.compile(r"[\{\[]\s*\"(?:action|tool|tool_name|args)\"\s*:")

#: A bare ACTION-MARKER tag a model leaks INSTEAD of (or just before) its JSON call —
#: machine text, never the model's prose, in two spellings:
#:   * `<action>NAME</action>` — the model's OWN call syntax (`_tagged_action`): with a
#:     JSON body it parses; without one it is still a CALL ATTEMPT (2026-12-05, session
#:     architect: "… <action>batch</action>").
#:   * `<action_type>tool_use</action_type>` — an Anthropic-block drift the model PREPENDS
#:     to its JSON (33× in session `architect`): 32 carried the call, but the LAST turn
#:     emitted the tag ALONE. No rule matched, so the bare marker was shipped as the
#:     turn's ANSWER (the operator saw machine text in the chat) — the SAME failure as
#:     `<action>batch</action>`, one alphabet further (2026-12-05, operator screenshot).
#: Both names are matched, and the JSON keys are read at BOTH ends of the tag.
_BARE_ACTION_TAG_RE = re.compile(
    r"<action(?:_type)?>\s*[A-Za-z_.]+\s*</action(?:_type)?\s*>", re.I)


def looks_like_json_action(text):
    """True when `text` is a (possibly malformed/truncated) tool-call JSON OR the
    model's native DSML/Hermes markup — machine text never shown as a chat reply."""
    t = (text or "").strip()
    if _looks_like_dsml(t) or _looks_like_tool_markup(t):
        return True
    # 2026-12-01: a call wrapped in the bare `<tool_call>…</tool_call>` envelope
    # (no `<function=>`/`<arg_key>`) is machine text too — it must never be
    # painted as the model's prose answer (session c712b83b0f68).
    if _tool_call_envelope_body(t):
        return True
    if "<arg_value>" in t and "</arg_key>" in t:
        return True
    # 2026-11-21: an object inside a QUOTATION is prose, not a call — a report writes
    # `POST /api/tools/call {"tool":"fs.read"}` or 'the sentence … {"tool":"fs.read"} …'
    # and the "anywhere" match below made that sentence the turn's action (session
    # b7329cccf94c: the call ran, failed, re-fired the repeat guard five times, and a
    # real finish summary was discarded as "the turn ended before a final answer").
    # Mask first — backticks AND well-formed `'…'` spans (`textkit.quotation_ranges`).
    t = mask_quotations(t).strip()
    # 2026-12-05 (session architect): the model wrote its legacy action TAG with NO
    # JSON body and closed the message with it ("… <action>batch</action>", and now the
    # drifted `<action_type>tool_use</action_type>`). No rule fired, so the bare tag was
    # shipped as the turn's ANSWER — the chat showed machine text and the user got no
    # reply (the turn looked "stuck"). A bare ACTION-MARKER tag at the message's
    # conclusion is a CALL ATTEMPT (`_BARE_ACTION_TAG_RE`), never prose.
    _bare = _BARE_ACTION_TAG_RE.search(t)
    if _bare and not t[_bare.end():].strip():
        return True
    if t.startswith(("{", "[")):
        return ('"action"' in t) or ('"tool"' in t) or ('"args"' in t)
    # 2026-12-01 (session architect): the classifier and the PARSER shared ONE brittle
    # tail predicate (`textkit._TAIL_ONLY`). When the model's `<json>` footer drifted
    # (a DOUBLED `</json>`), the parser found no action AND this classifier called the
    # message prose — so the raw `{"action":…}` envelope was shipped as the model's
    # ANSWER and the turn stopped, with NO retry note (the operator saw the envelope in
    # the chat). A `<json>`-wrapped object is machine text whatever the footer looks
    # like: judge the INNER object (tags removed) — a mid-sentence mention, e.g. prose
    # that merely QUOTES the wrapper, still starts with prose and stays prose below.
    #
    # 2026-12-01 (session 5033e643711a, "Master"): the model drifted the wrapper NAME to
    # `<action>{"action":"todo.write",…}</action>`, which this test did not know either —
    # so it too was shipped as the answer and the turn stopped. Strip the tag of ANY
    # single wrapper, not just `json`: the name is drift, the object inside is the call.
    _unwrapped = re.sub(r"</?\s*[A-Za-z_][\w.:-]*\s*>", " ", t).strip()
    if _unwrapped != t and _unwrapped.startswith(("{", "[")):
        return ('"action"' in _unwrapped) or ('"tool"' in _unwrapped) \
            or ('"args"' in _unwrapped)
    # 2026-12-02 (session b7329cccf94c, A54): the model began the object with a stray
    # `<` and NO tag name (`<{"action":"batch",…}`), so no rule fired and the raw call
    # was shipped as the chat answer. A leading run of wrapper/punctuation characters
    # is not prose — strip it and judge the object the same way.
    _bare = t.lstrip("<`*>#= \t\r\n")
    if _bare != t and _bare.startswith(("{", "[")):
        return ('"action"' in _bare) or ('"tool"' in _bare) or ('"args"' in _bare)
    # 2026-11-21: the model also writes PROSE then its call in ONE message
    # ("Vado avanti da solo…  {"action":"tool","tool":"python.run", …}"). The old
    # `startswith` gate treated that as a normal ANSWER, so when the call did not
    # parse into an action (raw newlines / unescaped quotes) the raw JSON was
    # painted in the chat and the turn stopped as `user_pivot` (session
    # 5033e643711a). An object whose FIRST key is an action key and that ENDS the
    # message is a call attempt — never a reply.
    #
    # 2026-11-22 (session 4dc73d4ef973): a REPORT wrote a dispatch back in plain
    # prose, mid-sentence, with no backticks — and the "anywhere" match below made
    # that example the turn's action, executing ghost dispatches with a "..." goal.
    # Only the message's CONCLUSION can be a call; a complete object embedded in a
    # sentence is prose about a call. An UNCLOSED value is still a call attempt
    # (the model was cut off), which the scanners cannot see as a balanced span.
    for _s, _e, _obj in tail_json_spans(t):
        if isinstance(_obj, dict) and any(
                k in _obj for k in ("action", "tool", "tool_name", "args")):
            return True
    _m = _TAIL_CALL_RE.search(t)
    while _m:
        _end = json_value_end(t, _m.start())
        if _end is None:
            # An UNCLOSED value (the model was cut off) is a call attempt.
            return True
        if not t[_end:].strip():
            # 2026-12-05 (session 5033e643711a, "Master"): the object CLOSES but its
            # JSON is malformed — the model wrote `{"action": "tool": "tool", "tool":
            # "fs.write", "args": {…}}`, DOUBLING the `:` after the first value.
            # `tail_json_spans` cannot parse it, `json_value_end` DOES find the
            # balanced end, so NO rule fired: the raw envelope was shipped as the
            # turn's ANSWER (the chat showed machine text, the intended `fs.write`
            # never ran, and the turn closed `stop_reason="goal_reached"`,
            # `error:false`). A call-shaped object that CONCLUDES the message is a call
            # attempt whether or not it parses; only a valid object WITHOUT an
            # action/tool key is the model's own JSON artifact (`_JSON_ACTION_KEYS`,
            # JAG-304) and stays prose.
            try:
                _obj = json.loads(t[_m.start():_end])
            except (ValueError, TypeError):
                return True
            if isinstance(_obj, dict) and any(
                    k in _obj for k in ("action", "tool", "tool_name", "args")):
                return True
        _m = _TAIL_CALL_RE.search(t, _m.end())
    return False


# JAG-304: a parsed JSON OBJECT is only an ACTION ATTEMPT when it carries one of
# these top-level keys (an action name, a tool name/args, or a raw tool-arg key).
# A dict with NONE of them is the model's own JSON ARTIFACT — a JSON Schema, a
# response envelope, a data record — i.e. its ANSWER, not a stray action.
_JSON_ACTION_KEYS = ("action", "tool", "tool_name", "args", "todos", "steps")
_JSON_TOOL_ARG_KEYS = ("command", "path", "content", "url", "query", "pattern")


def _looks_like_action_dict(act):
    """True when a parsed JSON dict is a (possibly malformed) action/tool call.

    JAG-304: the chat loop used to reject ANY parsed dict as a stray action
    ("That was not a valid action"), so a worker/coordinator that delivered its
    own JSON artifact (a JSON-Schema, a response envelope) as the answer was
    nagged into needless retries — and could be halted at four in a row. Only a
    dict that actually carries an action- or tool-signalling key is an attempt.
    """
    if not isinstance(act, dict):
        return False
    keys = set(act)
    if keys & set(_JSON_ACTION_KEYS):
        return True
    return bool(keys & set(_JSON_TOOL_ARG_KEYS))


def _tool_near_misses(name, limit=6):
    """Enabled tool names a bad `tool`/`action` value most likely MEANT.

    Measured 2026-11-01 on GAIA: the model emitted `{"action":"web"}`, then
    `{"action":"http"}`, then `{"action":"browser"}`, and the rejection named no
    tool at all — so it kept guessing instead of reading the registry. A rejection
    is only useful if it shortens the search.
    """
    want = str(name or "").strip()
    if not want:
        return []
    try:
        from longrun.tools import registry
        names = [t["name"] for t in registry.catalog()
                 if t.get("name") and t.get("enabled", True)]
    except Exception:  # noqa: BLE001 — a rejection must never fail on the registry
        return []
    # 2026-12-08 (operator screenshot): a HARNESS action is not in the registry
    # catalogue, so a bounce for a todo name suggested `git.tag_create, job.create,
    # team.create` — none of them a todo action. Offer the real destinations.
    names += [n for n in ("todo.write", "todo.update", "todo.replan")
              if n not in names]
    low = want.lower()
    hits = [n for n in names
            if n == want or n.lower() == low
            or n.split(".")[0] == low or n.split(".")[-1] == low
            or n.startswith(low + ".")]
    if not hits:
        import difflib
        hits = difflib.get_close_matches(want, names, n=limit, cutoff=0.6)
    hits = sorted(hits)
    # 2026-12-08: when the name is a TODO action, the three real harness actions
    # are the answer — lead with them, never with a same-verb tool in another
    # namespace (`git.tag_create` is not what `todo__create` meant).
    if low.split(".")[0] in ("todo", "todos") \
            or re.split(r"[._]+", low)[0] in ("todo", "todos"):
        hits = ([n for n in hits if n.startswith("todo.")]
                + [n for n in hits if not n.startswith("todo.")])
    return hits[:limit]


def _tool_by_args_and_name(raw, args):
    """The enabled tool a hallucinated NAME most likely meant: its schema accepts
    `args` AND its name shares a word with `raw`, else "".

    2026-12-08 (operator screenshot, session `architect`): `tool__write` with
    `{"path","content"}`. The ARGS alone are ambiguous — `improve.forge` accepts those
    two keys as well, so the tightest-schema rule (`_args_of_which_tool`) answered with
    the WRONG tool, and name similarity alone answered `todo.write`, which accepts
    neither key. The two signals together are decisive: only `fs.write` accepts these
    keys AND carries the word "write" the model used.
    """
    if not isinstance(args, dict) or not args or not raw:
        return ""
    try:
        from longrun.tools import registry
        rows = registry.catalog()
    except Exception:  # noqa: BLE001 — a note must never fail on the registry
        return ""
    toks = {t for t in re.split(r"[^a-z0-9]+", str(raw).lower()) if t}
    keys = set(args)
    hits = []
    for t in rows:
        name = str(t.get("name") or "")
        if not name or not t.get("enabled", True):
            continue
        try:
            props = set(((registry.tool_spec(name) or {}).get("schema") or {})
                        .get("properties") or {})
        except Exception:  # noqa: BLE001
            continue
        if not props or not keys <= props:
            continue
        segs = {s for s in re.split(r"[^a-z0-9]+", name.lower()) if s}
        if not (segs & toks):
            continue
        hits.append((len(props ^ keys), name))
    hits.sort()
    return hits[0][1] if hits else ""


def _args_of_which_tool(act):
    """The ONE enabled tool whose input schema accepts exactly these keys, else "".

    Measured 2026-12-06 (session `architect`, 24 retry injections): the model
    repeatedly emitted a tool's ARGUMENTS as a bare object —
    `{"path": …, "edits": [...]}` is `fs.edit`'s input, `{"path": …,
    "start_line": …}` is `fs.read`'s — and the generic "not a valid action" never
    said so, costing one model round per attempt. The tightest matching schema
    wins (smallest symmetric difference); "" means the shape is not one tool's.
    """
    if not isinstance(act, dict) or not act:
        return ""
    keys = {str(k) for k in act}
    if keys & set(_JSON_ACTION_KEYS):
        return ""          # an attempt that already names or claims an action
    try:
        from longrun.tools import registry
        rows = registry.catalog()
    except Exception:  # noqa: BLE001 — a note must never fail on the registry
        return ""
    scored = []
    for t in rows:
        name = str(t.get("name") or "")
        if not name or not t.get("enabled", True):
            continue
        try:
            props = set(((registry.tool_spec(name) or {}).get("schema") or {})
                        .get("properties") or {})
        except Exception:  # noqa: BLE001
            continue
        if props and keys <= props:
            scored.append((len(props ^ keys), name))
    scored.sort()
    return scored[0][1] if scored else ""


def _invalid_action_note(act, answer=""):
    """The retry note for a reply that is neither a tool call nor a plain answer.

    It carries everything the model needs to recover WITHOUT a second guess: the
    offending snippet, the only three valid shapes, the tools it probably meant,
    and the exact discovery calls that return a description or a full schema.
    """
    try:
        snip = json.dumps(act, ensure_ascii=False)[:220]
    except Exception:  # noqa: BLE001
        snip = redact_dsml(str(act if act is not None else answer))[:220]
    # 2026-12-09 (operator: "the retry shall name WHICH tool was called wrong"):
    # the opening line buried the offender inside a JSON snippet, so after a few
    # turns no human scanning the chat could match a retry to its call — an
    # invalid call never earns a tool card (nothing ran), so the quote is its only
    # record. Lead with the WHO and the WHY in plain words; the snippet stays as
    # the exact record. All downstream pins match on the
    # "That was not a valid action" prefix, which is unchanged.
    _who = ""
    if isinstance(act, dict):
        _raw0 = act.get("tool") or act.get("tool_name") or act.get("action") or ""
        if isinstance(_raw0, str) and _raw0.strip():
            try:
                _is_harness = _raw0.strip() in HARNESS_ACTION_NAMES
            except Exception:  # noqa: BLE001
                _is_harness = False
            if _is_harness:
                _who = (': "%s" is a harness action, not a tool — it needs '
                        "its payload" % _raw0.strip()[:80])
            else:
                _who = ': unknown tool "%s"' % _raw0.strip()[:80]
        else:
            _who = ": no tool named (bare arguments, no envelope)"
    # BUG-009 (2026-12-13): the example used to be plain concatenation and the
    # observed refusal contained doubled braces (`"args":{{...}}}}`) from the
    # model's own text. Build it with json.dumps so the quoted shape always
    # json.loads() cleanly, and never interpolate caller text into it.
    _example = json.dumps({"action": "tool", "tool": "<name>", "args": {}})
    lines = [
        "That was not a valid action%s. You emitted: " % _who + snip,
        "Emit either %s for a real tool, a top-level harness action "
        "(todo.write / todo.update / todo.replan), or answer the user in "
        "plain prose (no JSON)." % _example,
    ]
    _same_ns_hit = ""
    if isinstance(act, dict):
        raw = act.get("tool") or act.get("tool_name") or act.get("action") or ""
        _argv = act.get("args") if isinstance(act.get("args"), dict) else None
        # 2026-12-12 (session `architect` screenshot): the model emitted
        # `batch__batch` with {"calls":[...]} — the harness action `batch` with a
        # doubled namespace. `batch` is a top-level harness action, never a tool:
        # name the exact shape so one retry fixes it.
        if isinstance(raw, str) and raw.strip().lower().replace("-", "_").replace(".", "_") in ("batch__batch", "batch_batch"):
            lines.append(
                '`batch__batch` is not a tool — `batch` is a top-level harness action, not a '
                'namespaced tool. Emit {"action":"batch","calls":[{...},{...}]} with NO "tool" key.')
            return "\n".join(lines)
        # 2026-12-08 (operator screenshot, session `architect`): a name-SIMILARITY guess
        # that contradicts the emitted inputs is worse than no guess. The model sent
        # `tool__write` with {"path","content"} — exactly `fs.write`'s inputs — and the
        # note answered "Did you mean: todo.write ?", a harness action that takes no such
        # thing. The ARGS are evidence of the intent; the spelling of a hallucinated name
        # is not. When the args identify ONE tool, name it and drop the spelling guess.
        # The first case is the measured one: the model read the envelope's `"tool"` KEY
        # as a namespace and emitted `tool`, `tool__write`, `tool__get`, `tool__todo_update`
        # — four rounds of "not a valid action" for one file it wanted to write.
        _shape = _tool_by_args_and_name(raw, _argv) if _argv else ""
        if isinstance(raw, str) and _shape:
            if re.split(r"[._]+", raw)[0] in ("tool", "tools", "action"):
                lines.append(
                    '`%s` is not a tool name — `tool` is the ENVELOPE KEY, not a '
                    "namespace. Your args are `%s`'s inputs: "
                    '{"action":"tool","tool":"%s","args":{…}}.'
                    % (raw, _shape, _shape))
            else:
                lines.append(
                    '`%s` is not a tool. Your args are `%s`\'s inputs: '
                    '{"action":"tool","tool":"%s","args":{…}}.'
                    % (raw, _shape, _shape))
        elif isinstance(raw, str):
            near = _tool_near_misses(raw)
            if near:
                # Same-namespace hallucination (measured 2026-12-09, session
                # `architect`, screenshot): the model sent `shell.acceptance`
                # with `{"path": "tests/acceptance/….py"}` right after running
                # the same file via `shell.exec`. `shell.exec` IS the closest
                # name, but "Did you mean: shell.exec ?" alone does not say HOW:
                # `shell.exec` needs `{"command": …}`, not `{"path": …}`, so the
                # model burns a second round (often a registry lookup) to learn
                # what one line could have taught. Name the namespace's real
                # members, give the exact envelope, and call out the arg mismatch
                # — then skip the generic registry tutorial below (the tool IS
                # identified, cf. the bare-args precedent): one actionable retry
                # instead of two round-trips.
                _ns = str(raw).split(".")[0].lower() if "." in str(raw) else ""
                _same = [n for n in near
                         if str(n).split(".", 1)[0].lower() == _ns] if _ns else []
                if _same:
                    _target = str(_same[0])
                    try:
                        from longrun.tools import registry as _reg_ns
                        _tool_names = {str(t.get("name") or "")
                                       for t in _reg_ns.catalog()
                                       if t.get("name") and t.get("enabled", True)}
                        if _target not in _tool_names:
                            # A harness-action namespace (`todo.*`): the real
                            # destinations are actions, not tools — keep the old
                            # "Did you mean" + tutorial contract (pinned by
                            # 7a6a9437e03e F1/F2).
                            raise KeyError(_target)
                        _spec = (_reg_ns.tool_spec(_target) or {}).get("schema") or {}
                        _props = set(_spec.get("properties") or {})
                        _req = [str(r) for r in (_spec.get("required") or [])]
                        _members = sorted({
                            str(t.get("name") or "") for t in _reg_ns.catalog()
                            if str(t.get("name") or "").startswith(_ns + ".")
                            and t.get("enabled", True)})[:6]
                    except Exception:  # noqa: BLE001
                        # Not a real tool namespace (harness actions like
                        # `todo.*`, or a registry failure): keep the old
                        # contract — the near-miss list + tutorial below.
                        lines.append("Did you mean: %s ?" % ", ".join(near))
                    else:
                        _tmpl = ('{"action":"tool","tool":"%s","args":{%s}}'
                                 % (_target, ", ".join('"%s": <…>' % r for r in _req)
                                    if _req else '{"action":"tool","tool":"%s","args":{…}}'
                                    % _target))
                        _line = ('`%s` does not exist. The `%s` namespace has only: %s. '
                                 'Emit %s.' % (raw, _ns, ", ".join("`%s`" % m
                                                                    for m in _members) or
                                                ("`%s`" % _target), _tmpl))
                        if isinstance(_argv, dict) and _argv and _props \
                                and not set(_argv) <= _props:
                            _line += (' Your {%s} are NOT `%s`\'s inputs.'
                                      % (", ".join(sorted(str(k) for k in _argv)),
                                         _target))
                            if _target == "shell.exec" and str(
                                    (_argv or {}).get("path") or "").endswith(".py"):
                                _line += (' To run a Python file: {"action":"tool",'
                                          '"tool":"shell.exec","args":{"command":'
                                          '"python3 %s"}}.' % str(_argv.get("path")))
                        lines.append(_line)
                        _same_ns_hit = _target
                else:
                    lines.append("Did you mean: %s ?" % ", ".join(near))
    # Measured live 2026-11-02 (session 777378644e9c): the model emitted
    # `{"action":"tool","shell":"x"}` twice inside one turn — it put the tool name in a
    # KEY and expected the value to be the argument. A generic rejection costs a whole
    # model round-trip per attempt, so name that exact mistake.
    if isinstance(act, dict) and str(act.get("action") or "") == "tool" \
            and not (act.get("tool") or act.get("tool_name") or act.get("name")):
        lines.append(
            '"action":"tool" names no tool: the NAME goes in "tool" and every input in '
            '"args" — e.g. {"action":"tool","tool":"shell.exec","args":{"command":"…"}}. '
            'A top-level key like "shell" is neither the tool name nor an argument.')
    _args_tool = _args_of_which_tool(act)
    if _args_tool:
        lines.append(
            'Those are the ARGUMENTS of `%s`, sent with no envelope. Wrap them in '
            'ONE call: {"action":"tool","tool":"%s","args":<that object>}.'
            % (_args_tool, _args_tool))
    elif not _same_ns_hit:
        lines.append(
            "Do not guess a name or an argument — read the registry: "
            '`self.tools {query:"<words>"}` lists the tools matching those words with '
            'their one-line description, `self.tools {tool:"<name>"}` returns the tool\'s '
            "FULL input schema (every property, its type, which are REQUIRED) plus a "
            "valid example call. `self.tools {}` dumps the whole index.")
    return "\n".join(lines)


def _empty_schema(tool):
    """The contract dict of `tool` (harness action, registry or promoted); {} if none.

    ONE resolver: `_empty_required` and `_empty_alternatives` both read THIS, so a
    `required` contract and an either-or one can never be resolved from two
    different places and drift apart. Never raises.
    """
    try:
        from longrun.tools import registry as _reg
        sch = _reg.TOOL_SCHEMAS.get(str(tool or "")) or {}
        if not sch:
            # Promoted tools (agentcall.launch, …) live outside TOOL_SCHEMAS;
            # their contract is on the registry row (tool_spec) — same root
            # cause as the 2026-12-13 harness-action fix, one namespace over.
            sch = (_reg.tool_spec(str(tool or "")) or {}).get("schema") or {}
        return sch if isinstance(sch, dict) else {}
    except Exception:  # noqa: BLE001 — a note must never break a turn
        return {}


def _empty_required(tool):
    """`[(name, type), …]` for the REQUIRED args of `tool`; () when it needs none.

    ONE resolver for the empty-call notes and the repeat retry, so the two can never
    disagree about the contract. Never raises.

    2026-12-13 (operator screenshot, session `Architect`): a HARNESS ACTION
    (`todo.update`) has no REGISTRY schema, so this returned () and the malformed
    call was dispatched instead of taught — the model looped `todo.update {"steps":[]}`
    because nothing ever told it `steps` is required. Answer the harness contract too.
    """
    if str(tool or "") in HARNESS_ACTION_NAMES:
        return _HARNESS_ACTION_REQUIRED.get(str(tool), ())
    sch = _empty_schema(tool)
    required = [str(a) for a in (sch.get("required") or [])]
    props = sch.get("properties") or {}
    return tuple((n, (props.get(n) or {}).get("type") or "value")
                 for n in required)


def _empty_alternatives(tool):
    """`[[(name, type), …], …]` for an EITHER-OR tool contract; [] when none.

    A tool whose schema declares `anyOf` has NO plain `required` (the two are
    exclusive in the validator), so `_empty_required` answers () and an empty
    call was never taught: it reached the gate and came back as a raw
    "needs exactly one of …" (measured: `agentcall.wait` with `input "{}"`, two
    cards in session `architect`). Never raises.
    """
    if str(tool or "") in HARNESS_ACTION_NAMES:
        return []
    sch = _empty_schema(tool)
    props = sch.get("properties") or {}
    out = []
    for branch in (sch.get("anyOf") or []):
        names = [str(n) for n in (branch or {}).get("required") or []]
        if names:
            out.append([(n, (props.get(n) or {}).get("type") or "value")
                        for n in names])
    return out


def _empty_template(tool):
    """The exact minimal JSON envelope naming every REQUIRED arg of `tool`.

    ALWAYS valid JSON — a model copies this string verbatim, so nothing else may
    be concatenated onto it. An either-or tool has no plain `required`: the
    template names the FIRST alternative and the NOTE lists the rest.
    """
    req = _empty_required(tool) or (_empty_alternatives(tool) or [[]])[0]
    return '{"action":"tool","tool":"%s","args":{%s}}' % (
        tool, ", ".join('"%s": <%s>' % (n, t) for n, t in req))


def _offer_native_schema(tool, native_tools, added, limit=4):
    """Append `tool`'s OpenAI schema to THIS turn's native list; True when added.

    Root cause (measured 2026-12-10, session `architect`): the native `tools=`
    request carries only the 23 CORE schemas (`llm.native_tools_max`). A model
    that has read a non-core tool elsewhere (the architect prompt names
    `git.note_add`; `self.tools {tool:…}` prints its schema) can still emit a
    NATIVE call to that name — the provider does not validate the name — but the
    request held NO schema for it, so every such call arrived with `arguments={}`.
    Repeating "supply the payload" taught the model nothing: it answered eight
    empty `git.note_add` calls in a row while the ADVERTISED `self.tools` carried
    its arguments in the same turn. Offering the schema for the next round is the
    one fact the retry could add; never invent the payload itself.

    Bounded (`limit` distinct additions per turn) so a model that hallucinates
    names cannot grow the request without limit. Fail-safe: any error is False.
    """
    if not isinstance(native_tools, list) or not native_tools:
        return False
    if tool in added or len(added) >= limit:
        return False
    try:
        from longrun.tools import registry as _reg
        extra = _reg.openai_tools(names=[str(tool)])
    except Exception:  # noqa: BLE001 — a schema offer must never break a turn
        return False
    if not extra:
        # 2026-12-13: a HARNESS ACTION has no registry schema, so the offer above is
        # empty and the model was never taught the payload it kept omitting. Offer the
        # shape that already exists (same root cause as the 2026-12-10 git.note_add fix).
        _ha = _harness_action_openai(str(tool))
        extra = [_ha] if _ha else []
    if not extra:
        return False
    # 2027-01-01 (session `architect`): the offer must not append a schema
    # whose WIRE name is already in this turn's list. The base list dedupes
    # inside `openai_tools`, but this door appended blindly: a tool whose
    # wire spelling (`a__b`) was already offered — as a core schema or by an
    # earlier offer — entered twice, and the provider rejected the NEXT
    # request with "Tool names must be unique" (400), killing the turn into
    # its fallback chain. Already-present counts as offered: the retry note
    # ("the schema IS in the native list now") stays true.
    _present = set()
    for _t in native_tools:
        if isinstance(_t, dict):
            _n = (_t.get("function") or {}).get("name")
            if _n:
                _present.add(_n)
    _fresh = []
    for _t in extra:
        _n = (_t.get("function") or {}).get("name") if isinstance(_t, dict) else None
        if _n is not None and _n in _present:
            continue
        if _n is not None:
            _present.add(_n)
        _fresh.append(_t)
    added.add(tool)
    if not _fresh:
        return True
    native_tools.extend(_fresh)
    return True


def _empty_call_note(tool, args, act=None, native_offered=False):
    """The retry for a tool call that carries NO payload for a tool that NEEDS one.

    Measured 2026-12-08 over 6,625 tool cards (434 failures): 62 were
    argument-contract rejections, and 25 of those were calls that arrived with an
    EMPTY `args` object — every one on a small/flash model. They were dispatched
    anyway, failed the schema pre-dispatch, and were painted as a red
    `python.run input {}` card plus "Tool … FAILED — do not report it as done".
    The operator read that as a harness bug ("i cant see any tool call or err"),
    and each one costs a full model round-trip. A call with no payload for a tool
    whose schema REQUIRES one can never succeed, so it is a malformed ACTION, not
    a tool result.

    `native_offered` says the caller just added this tool's schema to the turn's
    native `tools=` list (see `_offer_native_schema`): the retry then names that
    fact, because "supply the payload" alone cannot be obeyed by a native call
    the request never described.

    Returns "" when the call is not that case, so the caller dispatches normally:
    a tool with NO required arguments really may be called with `{}` (`self.tools`,
    `self.info`), and an unknown/promoted/MCP name is left to dispatch, which owns
    the real reason.
    """
    if not isinstance(args, dict) or args:
        return ""
    required = _empty_required(tool)
    alternatives = [] if required else _empty_alternatives(tool)
    if not required and not alternatives:
        return ""
    _err = act.get("args_error") if isinstance(act, dict) else ""
    _native = bool(isinstance(act, dict) and act.get("_native"))
    if isinstance(_err, str) and _err.strip():
        why = ("its arguments arrived MALFORMED/TRUNCATED and could not be parsed "
               "(%s…)" % _err.strip()[:200])
    elif native_offered:
        why = ("it arrived as a NATIVE function call with NO arguments, because the "
               "request had not offered that function's schema (the native tool list "
               "is capped). The schema IS in the native list now")
    elif _native:
        why = ("it arrived as a NATIVE function call with NO arguments, but that "
               "function is not in the request's native tool list, so the provider "
               "could not deliver any")
    else:
        why = "it carried NO arguments"
    _tail = ("Emit the call again with the arguments: %s" % _empty_template(tool))
    if _native or native_offered:
        _tail += (" If the native call still arrives empty, write that same JSON as "
                  "TEXT in your answer instead.")
    if alternatives:
        # The note lists EVERY branch (the schema's `anyOf` declares "at least one";
        # a handler may tighten it to exactly one, as agentcall.wait does).
        _want = "ONE of: %s" % " or ".join(
            " + ".join("`%s` (%s)" % (n, t) for n, t in alt) for alt in alternatives)
        return (
            "You called `%s` but %s, so NOTHING was executed — the harness never "
            "invents or reuses a payload. It REQUIRES %s. %s"
            % (tool, why, _want, _tail))
    return (
        "You called `%s` but %s, so NOTHING was executed — the harness never "
        "invents or reuses a payload. It REQUIRES %s. %s"
        % (tool, why,
           ", ".join("`%s` (%s)" % (n, t) for n, t in required), _tail))


def _empty_missing_names(tool):
    """The REQUIRED arg names of a tool as `` `a`, `b` `` — for the repeat retry.

    The full `_empty_call_note` (with types and the exact template) is given on the
    FIRST identical empty call; repeats need the names plus the exact template, so
    every retry still carries the ONE fact a stuck native call is missing. Never
    raises.
    """
    req = _empty_required(tool)
    if req:
        return ", ".join("`%s`" % n for n, _t in req)
    alts = _empty_alternatives(tool)
    if alts:
        return "one of %s" % ", ".join(
            " + ".join("`%s`" % n for n, _t in a) for a in alts)
    return "its required payload"


# JAG-384: the announcement is often NOT the first sentence. Observed live: the
# turn goal "…non cambiare nulla proponi solo" got the reply "No: **non l'ho ancora
# provata sulla codebase**. …\n\nDa ora procedo **in sola lettura**: analizzo e
# propongo …". The START-anchored match MISSED it, so the nudge never fired and the
# turn ended (goal_reached, 0 open steps) with the model having promised work it
# never did. Match the verb at ANY sentence/line start too, allowing a short lead-in
# ("Da ora procedo", "Adesso analizzo", "Then I'll …").
# 2026-12-05 (operator, screenshots): measured against the announcements that got past
# this guard, SIX of nine missed. The list carried verbs of EXECUTION (eseguo, lancio,
# installo) but almost none of READING/CORRECTING — the words a coding turn actually
# starts with. "La corsa e' questa, ed e' precisa. Guardo il punto esatto e la chiudo."
# closed as `work complete · 14 rounds` with ZERO tools run: the report the operator
# filed. Added guardo, leggo, vedo, applico, sistemo, correggo, apro, scrivo, modifico,
# aggiungo, tolgo, testo, compilo, riavvio, prendo, faccio, vediamo, andiamo, rileggo,
# riscrivo, esamino, ispeziono, sostituisco, plus reading/checking/fixing/applying.
#
# Still a HEURISTIC on purpose: a lexical list cannot hold every verb, and "any
# first-person word" would fire on legitimate short answers ("Si.", "No: non l'ho
# provata"). The costs are asymmetric — a FALSE POSITIVE is one extra nudge in a turn
# that was ending anyway, a FALSE NEGATIVE is the harness declaring done on a promise.
_PROMISE_VERBS = (
    r"carico|procedo|eseguo|lancio|creo|installo|avvio|aggiorno|"
    r"verifico|controllo|continuo|cerco|consulto|analizzo|recupero|"
    r"preparo|inizio|comincio|elaboro|determino|sintetizzo|organizzo|"
    r"accedo|scarico|guardo|leggo|vedo|applico|sistemo|correggo|apro|"
    r"scrivo|modifico|aggiungo|tolgo|testo|compilo|riavvio|prendo|faccio|"
    r"vediamo|andiamo|rileggo|riscrivo|esamino|ispeziono|sostituisco|"
    r"espando|estendo|implemento|inserisco|rimuovo|elimino|pulisco|"
    r"costruisco|genero|migro|rifattorizzo|integro|committo|mergio|pusho|"
    r"stabilisco|rendo|riprovo|ritesto|riverifico|indago|traccio|"
    r"i'?ll|i will|i'?m going to|let me|loading|running|"
    r"reading|checking|looking|fixing|applying|inspecting|"
    # 2026-12-13 (session telegram): the model answered the verifier with
    # "Testing it now." and the turn SHIPPED the promise as its final answer —
    # the English gerunds were missing, so the guard never fired (the Italian
    # "testo" was there; "testing" was not). Gerunds only: past tense ("I
    # tested it: 3/3") is a result, not a promise. Also "trying" (the
    # worktree-route escape) and "working" (the classic dangling opener).
    r"testing|trying|writing|creating|updating|adding|removing|building|"
    r"generating|implementing|verifying|analyzing|executing|starting|"
    r"continuing|preparing|merging|committing|staging|working"
)
# 2026-12-14 (fix/promise-it): the live announcement "Prima verifico se ho un
# verbo che legge il DOM" MISSED — the prefix list had adesso/ora/poi/… but no
# "prima" (nor English "first"), so no verb could match at the anchor and the
# close loop took the prose path instead of the mid-work re-arm. Verbs are
# UNCHANGED ("verifico" already matches); bare check/verify stay OUT on
# purpose — a result tail like "Verify: 14/14" must not read as a promise.
_PROMISE_RE = re.compile(
    r"(?:^|\n|[.!?]\s+)\s*(?:\*\*)?"
    r"(?:da ora|adesso|ora|prima|poi|quindi|dopo|subito|allora|"
    r"first|then|now|next|soon|from now)?\s*(?:\*\*)?(?:" + _PROMISE_VERBS + r")\b",
    re.IGNORECASE)


def _looks_like_promise(text):
    """True when the reply only announces an action (and is not a result).

    JAG-74: "act, don't announce" — a reply that only promises work, in a turn
    where no tool ran, is nudged to actually do it (or conclude).

    2026-12-05 (operator, phone screenshot: "✓ work complete · 9 rounds" stamped on
    a reply whose last paragraph was *"Cosa faccio ora, senza chiedere: Aggiungo il
    test che manca"*). The guard had a 400-CHARACTER cap on the WHOLE message, so
    every reply with a real explanation AND a closing promise went through: the
    total was long, the announcement was still the thing the turn ended on.

    What makes a reply an announcement is not its total size — it is HOW IT ENDS.
    A result ends with numbers, a file, a verdict. An announcement ends with what
    the agent is about to do. So the cap moved from the whole text to the TAIL: the
    last ~400 characters must be checked, and a promise found there counts even in a
    3000-character answer.

    A real DELIVERY is still protected: the tail of a real report carries figures
    and identifiers, and `_PROMISE_RE` only matches a verb in the first-person at a
    sentence start, so "Ho corretto il file e i test passano: 14/14" in the tail is
    not a promise.
    """
    # Keep the RAW whitespace: `_PROMISE_RE` anchors a verb at start-of-string, a
    # NEWLINE or a sentence end. Collapsing whitespace (`" ".join(split())`) erases the
    # `\n` before a promise on its own line and misses it (2026-12-05: the operator's
    # reply is 573 raw chars; collapsed, its `\n\nAggiungo` loses the anchor).
    t = (text or "").strip()
    if not t:
        return False
    if len(t) <= 400:
        return bool(_PROMISE_RE.search(t))
    tail = t[-400:]
    # Start the tail at a sentence boundary when one is close, so a verb cut in half
    # by the slice cannot be read as an announcement.
    m = re.search(r"[.!?]\s+", tail[:80])
    if m:
        tail = tail[m.end():]
    return bool(_PROMISE_RE.search(tail))


def _advance_tool_failure_streak(previous_tool, previous_streak, tool,
                                 failed, gate_only=False):
    """Count consecutive execution failures for one tool, not across tools."""
    if not failed or gate_only:
        return 0
    if previous_tool == tool:
        return previous_streak + 1
    return 1


def _skill_hints(text, limit=3):
    """JAG-178: names of installed skills that best match `text`. Cheap keyword
    scoring — a name/title hit weighs more than a description hit — so a stuck
    model is nudged to READ the skill that actually covers the problem instead of
    guessing the syntax again."""
    try:
        from longrun.memory import skills
        words = set(re.findall(r"[a-z]{3,}", (text or "").lower()))
        words -= {"the", "and", "for", "with", "you", "are", "not", "this", "that",
                  "error", "failed", "unknown", "command", "tool", "run", "get", "set"}
        if not words:
            return []
        scored = []
        for s in skills.list_skills():
            name = str(s.get("name") or "")
            if not name or "." in name:
                # 2026-12-06 (operator: retry/nudge "a caso"): auto-mined skills are
                # named after the TOOL SEQUENCE that produced them
                # (`fs.write-shell.exec-fs.write-shell.exec`). Telling a stuck model
                # to "read the skill fs.write-shell.exec-fs.write-shell.exec" is noise:
                # a dot means a tool name, so those stay out of the nudges (they are
                # still readable through the `skills` tool).
                continue
            strong = (name + " " + str(s.get("title") or "")).lower()
            weak = str(s.get("description") or "").lower()
            score = sum(3 for w in words if w in strong) + sum(1 for w in words if w in weak)
            if score:
                scored.append((score, name))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [n for _, n in scored[:limit] if n]
    except Exception:  # noqa: BLE001
        return []


def _is_not_found_result(sub):
    """True when a tool result says the addressed object does not exist.

    The canonical envelope is architect._not_found: {ok: False, exit_code: 1,
    code: "not_found", subject: <id>, error: "<noun> not found: <id>"} — but
    the shape reaching the note site may also be a nested failure dict or a
    plain "not found" error, so all three are tolerated. A not_found is NOT
    an argument problem: the call was well-formed, the id is simply absent.
    """
    if not isinstance(sub, dict):
        return False
    if sub.get("code") == "not_found":
        return True
    failure = sub.get("failure")
    if isinstance(failure, dict):
        if failure.get("code") == "not_found":
            return True
        if "not found" in str(failure.get("message") or "").lower():
            return True
    return "not found" in str(sub.get("error") or "").lower()


_NOT_FOUND_LIST_TOOLS = (
    (("job.get", "job.list"), "job.list"),
    (("sessions.read", "sessions.lifecycle", "sessions.peek"), "sessions.list"),
    (("agent.get",), "agent.list"),
)


def _not_found_note(tool, sub, obs):
    """The note for a not_found result: list existing objects, never guess ids.

    Measured 2026-12-22 (session muse-f): job.get on a nonexistent id carried
    CORRECT arguments, yet the generic "fix the arguments and call the tool
    again" note sent the model probing J990 -> J996 -> J997. The object does
    not exist, so retrying with another guessed/incremented id cannot work;
    the one useful move is to LIST what does exist (or answer directly when
    the id was only a probe).
    """
    subject = sub.get("subject") if isinstance(sub, dict) else None
    list_tool = "the matching list tool"
    for prefixes, name in _NOT_FOUND_LIST_TOOLS:
        if any(tool == p or tool.startswith(p.split(".")[0] + ".")
               for p in prefixes):
            list_tool = name
            break
    who = ("id %s" % subject) if subject else "that id"
    return ("Tool %s answered not_found: %s does not exist — this is NOT an "
            "argument error, and do NOT retry with a guessed or incremented id "
            "(the next number will not exist either). Instead LIST the objects "
            "that do exist first (%s), then use a real id from that list. If "
            "the id was only a probe, say so in your answer directly instead "
            "of calling again.\n\n%s" % (tool, who, list_tool, obs))


def _is_nonretryable_result(sub):
    """True when a failed result is a REFUSAL or a duplicate — re-issuing with
    reworded arguments cannot change it (and, for a creating tool, IS the evasion).

    A guard refusal (`code: "refused"` or `retryable: False`) and a duplicate
    (`duplicate_of`, or the legacy "duplicate of job" text) both mean the call was
    WELL-FORMED and the harness/store said NO — not that the arguments are wrong.
    The generic failure note ("fix the arguments and call the tool again") must
    never reach these: measured 2026-12-26, a cleaning turn mutated its aim
    (`…-23/24/25`) to slip past the duplicate guard and minted 43 jobs — the note
    itself fabricated the evasion.
    """
    if not isinstance(sub, dict):
        return False
    if sub.get("retryable") is False or sub.get("code") == "refused":
        return True
    if sub.get("duplicate_of") or sub.get("already_exists"):
        return True
    err = str(sub.get("error") or "")
    return "duplicate of job" in err or "refusal, not an argument error" in err


def _refused_note(tool, obs):
    """The note for a guard REFUSAL / duplicate: NOT an argument error.

    It names the ONE useful move (reuse/dispatch the existing object, or state the
    real work) and forbids the move that loops: re-issuing the call with reworded
    arguments. Distinct from `_stuck_note`, which still asks the model to re-read
    the error and try another SYNTAX — for a refusal the syntax was already right.
    """
    return ("Observation for tool %s:\n%s\n\n"
            "SYSTEM (harness): that call was REFUSED — this is NOT an argument "
            "error, and re-issuing it with reworded arguments will not change the "
            "answer (for a creating tool, mutating the payload to slip past the "
            "guard is the exact loop the guard exists to stop). Do the ONE move "
            "the error names — reuse or dispatch the existing object, or state "
            "the real work — or move on and answer with what you have. Do NOT "
            "re-issue the same call with different arguments."
            % (tool, obs))


def _stuck_note(tool, obs, fail_streak, repeats, hints):
    """JAG-178: a socratic "you are stuck" nudge. The harness does NOT solve the
    problem — it makes the model ask the RIGHT questions (syntax? skill? another
    route? ask the user?) and reminds it that it has skills and tools."""
    why = []
    if fail_streak >= 2:
        why.append("'%s' has failed repeatedly in a row" % tool)
    if repeats >= 1:
        why.append("you just repeated the SAME call")
    return "\n".join([
        "Observation for tool %s:" % tool,
        obs,
        "",
        "SYSTEM (harness) — YOU ARE STUCK: %s." % ("; ".join(why) or "no progress"),
        "STOP and THINK before the next tool call. Ask yourself:",
        "  1) Is the command SYNTAX exactly right for this exact subcommand? (re-read the error above)",
        "  2) Have I READ the skill that covers this? You have skills — e.g. %s — "
        "read one with the `skills` tool (action=read, name=<skill>)."
        % (", ".join(hints) if hints else "check them in your system prompt"),
        "  3) Is there a DIFFERENT route to the same result that avoids this broken call?",
        "  4) If you cannot progress, ASK THE USER one precise question instead of retrying.",
        "Do NOT repeat the same call. Change approach, read a skill, or ask the user.",
    ])


def _repeat_block_note(tool, err, repeats, hints):
    """JAG-183: hard anti-loop directive. When the model re-issues an IDENTICAL
    call that already FAILED, the harness refuses to run it again (see the call
    site) and hands back this directive instead of a socratic question. Without it
    a stuck model burned the step budget looping and then resigned with a bare
    "mi fermo e chiedo" (session v176: 3x `adb ... input tap` -> exit 1)."""
    return "\n".join([
        "SYSTEM (harness) — CALL BLOCKED. It was NOT executed.",
        "You already ran exactly this `%s` and it FAILED:" % tool,
        "  %s" % ((err or "").strip() or "(no error text)"),
        "Re-running it verbatim will fail again. Do ONE of these NOW:",
        "  1) a DIFFERENT command / a different route to the same result;",
        "  2) READ the skill that covers this%s;"
        % ((" — e.g. " + ", ".join(hints)) if hints else " (check your system prompt)"),
        "  3) if it is truly blocked, answer the user with ONE precise question:"
        " what you tried, the EXACT error, and what you need from them.",
        "Do NOT repeat the same call.",
    ])


#: Model-facing pointer to the right session-inspection surface, used when a
#: `sessions.*` call is refused for repeating. One home: the naming of the
#: sessions verbs (peek/lifecycle/read/list) lives here.
_SESSIONS_SURFACE_HINT = ("read a session's TODOs/thread with `sessions.peek` "
                          "(session=<id>), its running/idle + goal verdict with "
                          "`sessions.lifecycle`, or the full transcript with "
                          "`sessions.read`")

#: Productive next call per repeated readonly tool (2026-12-27, session
#: telegram: `agent.list` re-emitted after dispatching J4 instead of waiting
#: on it). One home next to `_SESSIONS_SURFACE_HINT`; unknown tools keep the
#: generic route text in `_repeat_success_block_note`.
_REPEAT_NEXT_CALL = {
    "agent.list": ("you already hold the roster; the productive next calls are "
                   "`agentcall.launch {agents:[<A-id>],aim:...}` for a teammate, "
                   "`sessions.peek {session:<A-id>}` before reuse, or "
                   "`job.get`/`agentcall.wait` on the job you dispatched — "
                   "do not re-list"),
    "sessions.list": ("read a session with `sessions.peek {session:<id>}`, "
                      "check its running/idle + goal verdict with "
                      "`sessions.lifecycle`, or the full transcript with "
                      "`sessions.read` — do not re-list"),
    "job.get": ("wait on the dispatched job with `agentcall.wait {job:<id>}` "
                "(bounded — never poll `job.get` in a loop)"),
    "sessions.peek": ("wait bounded ONCE on the reply you already dispatched "
                      "with `sessions.wait {session:<id>}` (or `agentcall.wait`), "
                      "or read the full transcript ONCE with `sessions.read` — "
                      "do not re-peek to poll"),
}


# Volatile fields are masked by KEY (age/elapsed/run-id/...), never by shape:
# masking every number or hex id made a changed row count or hash look like
# the same observation (review critical, 2026-12-25 iteration 2).
_OBS_VOLATILE_KEY_RE = re.compile(
    r"\b(age|elapsed|duration|runtime|took|ts|timestamp|time|date|"
    r"started_at|updated_at|created_at|last_seen|last_event_at|ended_at|at|"
    r"run_id|session_id|trace_id|request_id|run|msgs|runs_today|created)"
    r"\b[\"']?(\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)", re.I)
# Listing counters that tick BY CONSTRUCTION on every poll (2026-12-27,
# session architect): `sessions.list` renders `msgs=<n>` and
# `ctx=<pct>% (<used>/<budget> tok)` per row — the CALLER's own row grows
# with every round-trip of the turn itself, so identity never repeated,
# `_same_obs_n` reset forever and `agent.list`/`sessions.list` loops were
# never recognised as repeats (measured live). Both are dressing: the
# material fact of a listing is WHICH sessions exist and their state text,
# which stays unmasked.
_OBS_CTX_RE = re.compile(
    r"(\bctx[\"']?\s*[:=]\s*)\d+(?:\.\d+)?%\s*\(\d+/\d+\s*tok\)", re.I)
# Peek/lifecycle dressing (2026-12-27, session telegram): threads.render
# emits `<msg 138-146 · 9 items · id=gN>` whose range/count advance on every
# poll of a RUNNING peer, and lifecycle.render emits goal
# steps/open/done/unproven/turns counters that tick while it runs. Neither
# is material state (a real todo completion flips `[doing]`->`[done]` in the
# ledger text, which stays unmasked) — masking only these known shapes
# keeps rows/hashes/percentages material per the iteration-2 rule.
_OBS_MSG_RANGE_RE = re.compile(r"(<msg\s+)\d+-\d+(\s*·\s*)\d+(\s+items?\s*·)")
_OBS_GOAL_COUNTERS_RE = re.compile(
    r"\b(steps|open|done|unproven|turns)\b([\"']?\s*[:=]\s*)(\d+)", re.I)
_OBS_DATE_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?"
    r"(Z|[+-]\d{2}:?\d{2})?)?\b")
_OBS_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}:\d{2}(\.\d+)?\b")
_OBS_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{12}\b")


def _obs_identity(obs):
    """Identity of an observation ignoring volatile dressing (2026-12-25).

    Listings (sessions.list/agent.list) carry age/timestamp/run-id fields that
    differ on every round, so a byte-identical comparison never repeats and
    `_same_obs_n` resets forever — measured: 87 rounds / 7.16M tok re-issuing
    identical successful calls. Only KNOWN volatile fields are masked, by key
    (age/elapsed/duration/timestamps/run-id/session-id values) plus bare
    dates/times/uuids. Material numbers and hashes are KEPT: rows=3 vs
    rows=100, a changed hash or a new percentage is progress, never a repeat
    (iteration 2: the first version masked every number/hex id and falsely
    blocked exactly those changes).
    """
    text = str(obs or "")
    text = _OBS_VOLATILE_KEY_RE.sub(lambda m: m.group(1) + m.group(2) + "<v>", text)
    text = _OBS_CTX_RE.sub(r"\1<v>", text)
    text = _OBS_MSG_RANGE_RE.sub(r"\1<v>\2<v>\3", text)
    text = _OBS_GOAL_COUNTERS_RE.sub(
        lambda m: m.group(1) + m.group(2) + "<v>", text)
    text = _OBS_DATE_RE.sub("<v>", text)
    text = _OBS_TIME_RE.sub("<v>", text)
    text = _OBS_UUID_RE.sub("<v>", text)
    return " ".join(text.split())


def _read_content_lines(obs):
    """Content lines of an fs.read observation, for overlap counting.

    A varying-window re-read (max_bytes/start_line/end_line changed) returns
    lines already seen for that path under a new call hash and a new exact
    observation, so neither the call-hash guard nor the exact normalized-obs
    guard ever accumulates (2026-12-25 Architect turn: 19 rounds, 1.04M tok).
    Lines are the unit: a growing prefix shares its lines verbatim, disjoint
    paging shares none. Literal backslash-n sequences are unescaped first so
    a JSON-encoded observation splits the same way.
    """
    text = str(obs or "").replace(chr(92) + "n", chr(10))
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def _norm_path_key(raw_path, sess=None):
    """Canonical key for the per-path repeat counters (J48.1 finding 2).

    Counters used to key on raw str(args["path"]), so ./src/x.py and
    src/x.py were different paths and alternating spellings evaded the
    guard. Resolve like the fs tools (registry.resolve_path against the
    session workspace, then the repo); fall back to a normalised join.
    """
    raw = str(raw_path or "")
    try:
        base = chat_workspace(sess) if sess else None
    except Exception:  # noqa: BLE001
        base = None
    try:
        from longrun.tools.registry import resolve_path
        for _b in (base or None, None):
            _p, _err = resolve_path(raw, base=_b)
            if _p and not _err:
                return _p
    except Exception:  # noqa: BLE001
        pass
    joined = raw if os.path.isabs(raw) else os.path.join(str(base or ""), raw)
    return os.path.normpath(joined)


def _read_overlap_frac(lines, seen):
    """Fraction of a read's significant lines already seen for its path.

    Only lines >=8 chars count and >=3 distinct are required (J48.1 LOW):
    short repetitive lines must not trip the guard on shape alone.
    """
    sig = [ln for ln in (lines or []) if len(ln) >= 8]
    if len(set(sig)) < 3 or not seen:
        return 0.0
    return sum(1 for ln in sig if ln in seen) / len(sig)


def _mutated_path_keys(tool, args, sess=None, tracked=()):
    """Normalised paths a call MUTATES (J48.1 finding 3).

    fs.edit/fs.write name their path. shell.exec/python.run edits used to
    leave per-path read state stale. For shell/python, scan string args
    for tracked paths; only tracked paths reset.
    """
    keys = set()
    t = str(tool or "")
    if not isinstance(args, dict):
        return keys
    if t in ("fs.edit", "fs.write"):
        if args.get("path"):
            keys.add(_norm_path_key(args["path"], sess))
        return keys
    if t in ("shell.exec", "shell", "python.run", "python"):
        tracked = set(tracked or ())
        if not tracked:
            return keys
        texts = [str(v) for v in args.values() if isinstance(v, str)]
        for _tk in tracked:
            if any(_tk in _txt for _txt in texts):
                keys.add(_tk)
        if len(keys) < len(tracked):
            for _txt in texts:
                for _tok in re.split(r"[\s'\";|&<>()\[\]{},]+", _txt):
                    _tok = _tok.strip("`")
                    if _tok and ("/" in _tok or _tok.endswith(".py")):
                        _nk = _norm_path_key(_tok, sess)
                        if _nk in tracked:
                            keys.add(_nk)
        return keys
    return keys


def _repeat_success_block_note(tool, repeats, hints, blocked_n=0):
    """The SUCCESSFUL twin of `_repeat_block_note` (2026-12-23).

    A verbatim call whose observation already came back byte-identical
    `repeat_success_cap` times cannot carry a new fact: the model holds those
    exact bytes. The old handling KILLED the whole turn (`same_call_repeat`), so
    a model that had merely chosen the WRONG surface lost the turn AND the goal
    (session `architect`, the A10 peek loop: 4 identical `sessions.list` calls
    for a request whose answer is `sessions.peek`, 8 steps, 1.08M tok, the todos
    never read). Block THIS call and steer to a DIFFERENT route; the turn
    continues, and it stops only if the steer is ignored past the cap.
    """
    if str(tool or "") in _REPEAT_NEXT_CALL:
        route = " — " + _REPEAT_NEXT_CALL[str(tool)]
    elif str(tool or "").startswith("sessions."):
        route = " — to " + _SESSIONS_SURFACE_HINT
    else:
        route = " that actually addresses the question"
    lines = [
        "SYSTEM (harness) — CALL BLOCKED. It was NOT executed.",
        "You already called `%s` and got the IDENTICAL observation — re-running it "
        "cannot return anything new." % tool,
    ]
    if blocked_n:
        # 2026-12-27 (session telegram): interpolate the per-hash blocked
        # count, harmonised with the failed lane's `repeat #N` — no two
        # consecutive steers for the same hash are byte-identical, so the
        # steer escalates instead of re-anchoring the loop. Legacy direct
        # calls (blocked_n=0) stay byte-identical for the I-2 bound
        # (pin 5cc3409581e6).
        lines.append("This is refusal #%d for this exact call in this chain — "
                     "the count only grows while you re-emit it." % blocked_n)
    lines += [
        "Do NOT repeat it. Do ONE of these NOW:",
        "  1) a DIFFERENT call%s;" % route,
        "  2) READ the skill that covers this%s;"
        % ((" — e.g. " + ", ".join(hints)) if hints else " (check your system prompt)"),
        "  3) if it is truly blocked, answer the user with ONE precise question.",
        "Do NOT repeat the same call.",
    ]
    return "\n".join(lines)


def _read_resume_call(cached, path=""):
    """The exact resume CALL for a TRUNCATED `fs.read` repeat, or "".

    2026-12-26 (operator, session `telegram` 07:57): an identical
    `fs.read {path, max_bytes:200}` of a 582735-byte file was re-served 4x and
    the block steer re-echoed that SAME 200 bytes under "The observation below
    is CACHED … byte-identical to what you already hold" — re-anchoring the
    model on the window it had to leave. Repeating a window returns the same
    bytes by definition, so the productive move is the NEXT window: name it,
    computed from the observation's OWN recorded resume point
    (`next_start_line`) and total, and DROP the cached bytes.
    """
    text = str(cached or "")
    if '"truncated": true' not in text and '"truncated":true' not in text:
        return ""
    m = re.search(r'"next_start_line":\s*(\d+)', text)
    if not m:
        return ""
    nxt = int(m.group(1))
    tot = re.search(r'"total_bytes":\s*(\d+)', text)
    got = re.search(r'"bytes":\s*(\d+)', text)
    call = ('fs.read {"path": "%s", "start_line": %d}' % (path, nxt) if path
            else 'fs.read {"start_line": %d}' % nxt)
    return "\n".join([
        "This `fs.read` was TRUNCATED — it returned only the FIRST %s bytes "
        "of %s." % (got.group(1) if got else "?", tot.group(1) if tot else "?"),
        "Repeating the same window returns those SAME bytes — it can never "
        "advance. Do NOT re-issue it. The ONE call that makes progress is:",
        call,
        "(omit `max_bytes`: the default reads far more than this window did.)",
    ])


def _repeat_cached_note(tool, repeats, cached, hints, path="", blocked_n=0):
    """Block note for a READ-ONLY repeat, with the cached observation.

    Same first line as `_repeat_success_block_note` (pins and renderers key
    on it), then the steer, then the observation the call returned last time:
    for a read-only call the model loses nothing by not re-executing — it
    holds these exact bytes — and the turn is never stopped for re-asking.
    The cached body is capped: its point is a reminder, not a re-read.

    A TRUNCATED read is the exception (2026-12-26): re-echoing the loop window
    only re-anchors the model on it, so the note hands the exact resume CALL
    instead of the cached bytes (`_read_resume_call`).
    """
    note = _repeat_success_block_note(tool, repeats, hints, blocked_n=blocked_n)
    body = str(cached or "").strip()
    resume = _read_resume_call(body, path)
    if resume:
        return note + "\n" + resume
    if body and blocked_n <= 1:
        # 2026-12-27: the cached body rides ONLY the first refusal of a
        # chain — later refusals would re-echo bytes the model already
        # holds and re-anchor the loop (same principle as
        # `_read_resume_call`). Legacy direct calls (blocked_n=0) keep
        # today's shape for pin 5cc3409581e6.
        note += ("\nThe observation below is CACHED from your last identical "
                 "call — it is byte-identical to what you already hold:\n"
                 + body[:8000])
    elif body:
        note += ("\nThe cached observation from your first refusal in this "
                 "chain is NOT re-echoed — you already hold those exact "
                 "bytes. Use them, or take the next call named above.")
    return note


def _repeat_receipt_note(tool, repeats, recorded, hints, blocked_n=0):
    """Block note for an IDEMPOTENT-WRITE repeat, with the recorded receipt.

    Same first line as `_repeat_success_block_note` (pins and renderers key
    on it), then the steer, then the observation the call ALREADY returned:
    the write succeeded once with exactly this outcome and a verbatim
    re-issue proved it stable (identical observation), so the call is NOT
    executed again — the recorded receipt below IS its result. The model
    loses nothing and gains the one thing the 2026-12-25 12:54 Architect
    loop lacked: its own successful outcome restated as final, so the NEXT
    step (which the receipt itself names, for tools that carry one) is the
    only productive move left.
    """
    note = _repeat_success_block_note(tool, repeats, hints, blocked_n=blocked_n)
    body = str(recorded or "").strip()
    if body and blocked_n <= 1:
        note += ("\nThe observation below is the RECORDED RECEIPT of your "
                 "earlier identical call — it already succeeded with exactly "
                 "this result and was NOT re-run:\n" + body[:8000])
    elif body:
        note += ("\nThe RECORDED RECEIPT from your first refusal in this "
                 "chain is NOT re-echoed — it already succeeded with "
                 "exactly that result, which you hold. Take the next "
                 "call named above.")
    return note


def _repeat_mint_note(tool, recorded, failed=False):
    """Block note for a verbatim MINTING repeat: recorded result, no execution.

    Same first line as `_repeat_success_block_note` (pins and renderers key
    on it). A minting call's second verbatim execution would create a second
    object, so it is answered from the RECORDED result of the first — the
    receipt naming the object that exists (success) or the exact failure
    (refusal) — and never re-executed in this turn.
    """
    lines = ["SYSTEM (harness) — CALL BLOCKED. It was NOT executed."]
    if failed:
        lines += [
            "You already ran exactly this `%s` in this turn and it FAILED. "
            "The recorded EXACT failure:" % tool,
            str(recorded or "").strip() or "(no recorded failure text)",
            "Re-emitting the identical call returns this recorded failure "
            "without executing — a repeated mint must never re-attempt the "
            "same refused create or create a second object.",
            "Do ONE of these NOW: a DIFFERENT call that addresses the "
            "question (dispatch/delete/wait on the object that exists), or "
            "answer the user with ONE precise question.",
        ]
    else:
        lines += [
            "You already ran exactly this `%s` in this turn and it "
            "SUCCEEDED. Its recorded receipt:" % tool,
            str(recorded or "").strip() or "(no recorded receipt)",
            "A verbatim re-issue would mint a SECOND object, so it is "
            "answered from the recorded receipt above and NOT executed again.",
            "Use the object the receipt names (dispatch/get/delete/wait on "
            "it), or make a DIFFERENT call with different arguments if a "
            "second, distinct object is truly the work.",
        ]
    return "\n".join(lines)


def _repeat_warn_note(tool, repeats, blocked_n=0):
    """VISIBLE warning for a successful-repeat chain past the blocked cap.

    2026-12-26 (operator order, THIRD recurrence of the `same_call_repeat`
    turn stop — sessions architect 2026-12-25 x2, telegram 2026-12-26): a
    SUCCESSFUL repeated call NEVER stops a turn again, in any lane. Past the
    blocked cap the chain is forgiven (its count restarts), the crossing is
    recorded (`_repeat_record`), and the refusal carries this warning: the
    model is told plainly that the call keeps being answered from the
    recorded result, that the turn will NOT die for it, and that the only
    bounds left are the content-blind budgets (`chat_tool_steps`,
    `chat_tool_iters`, keepgoing rounds) — so the productive move is to
    change approach or finish, not to test whether the harness blinks.
    """
    lines = [
        "SYSTEM (harness) — REPEAT WARNING: `%s` has been refused repeatedly "
        "with an identical result." % tool,
    ]
    if blocked_n:
        lines.append("This chain was FORGIVEN at refusal #%d — its count "
                     "restarted, but re-emitting the same call wastes a step "
                     "and changes nothing." % blocked_n)
        # 2026-12-27 (operator, session telegram): classify the crossing as a
        # harness-error signal about the agent's OWN loop, in one line it
        # cannot miss — 'waiting bounded' narration while re-emitting
        # peek/list is the loop this names.
        lines.append("SELF-OBSERVATION (harness error in YOUR loop): `%s` "
                     "refused #%d — recursive self observation and fix: name "
                     "the loop in one line, then take the named next call; "
                     "never re-emit with 'waiting' narration."
                     % (tool, blocked_n))
    nxt = _REPEAT_NEXT_CALL.get(str(tool or ""))
    if nxt:
        lines.append("Productive next call: " + nxt + ".")
    elif blocked_n:
        lines.append("Productive next call: a DIFFERENT call that actually "
                     "addresses the question.")
    lines += [
        "It is answered from the RECORDED result (cache/receipt above) and "
        "will NOT be re-executed. This turn will NOT be stopped for "
        "repeating a successful call — repetition of a success is never "
        "fatal here; the turn is bounded only by the step/iteration "
        "budgets, which this warning does not extend.",
        "Change approach, use the result you already hold, or finish.",
    ]
    return "\n".join(lines)


def _repeat_record(sess, tool, repeats, lane, signature=None):
    """Durable `repeat.answered` event for a forgiven repeat chain.

    Same pattern as `route.unmatched` (2026-12-25): the crossing leaves a
    queryable trace instead of a corpse. Fail-open: a trace must never
    break a turn. J55.1: the crossing ALSO mechanically registers one OPEN
    autodebug entry (deduped by slug) — prompt-only filing was violated
    2026-12-26, so the crossing itself writes it, on every lane that
    funnels through here (single/readpath/batch/batch-path).
    """
    try:
        from longrun.core import events as _events
        _events.publish("repeat.answered", session=(sess or {}).get("id"),
                        tool=tool, repeats=repeats, lane=lane)
    except Exception:  # noqa: BLE001 — a trace must never break a turn
        pass
    try:
        _register_repeat_autodebug((sess or {}).get("id") or "unknown",
                                   tool, repeats, lane, signature=signature)
    except Exception:  # noqa: BLE001 — registering must never break a turn
        pass


def _repeat_fail_warn_note(tool, repeats, recorded=""):
    """VISIBLE warning for a FAILED-repeat chain past its cap.

    2026-12-26 (operator order, the failed twin of the morning's contract):
    a FAILED repeated call NEVER stops a turn either — `failed_repeat` and
    `blocked_repeat` are abolished as stop reasons in every lane. Past the
    cap the chain is forgiven (its count restarts), the crossing is recorded
    (`_repeat_fail_record`), and the refusal/warning carries the RECORDED
    EXACT failure below, unmasked and untruncated: a repeat record that
    holds only a truncated slice or a digit-canonicalised signature starves
    the model of the one thing it needs — the exact cause (measured: the
    verbatim lane kept `obs[:300]`, the signature lane quoted only the
    signature's shape and stopped before the failure's own observation was
    even injected). Runaway cost is bounded by the content-blind budgets
    (`chat_tool_steps`, `chat_tool_iters`, keepgoing rounds, wall clock).
    """
    return "\n".join([
        "SYSTEM (harness) — REPEAT WARNING (failed): `%s` has failed repeatedly "
        "with the same error in this turn." % tool,
        "The recorded EXACT failure, unmasked and untruncated — this is "
        "the cause to act on:",
        str(recorded or "").strip() or "(no recorded failure text)",
        "SELF-OBSERVATION (harness error in YOUR loop): recursive self "
        "observation and fix — name the loop in one line, fix the cause "
        "the error names, and take a different route; never re-emit.",
        "This turn will NOT be stopped for repeating a failed call — no "
        "repeat guard (success or failure) kills a turn here; the turn is "
        "bounded only by the step/iteration budgets, which this warning "
        "does not extend.",
        "Change approach: fix the cause the error names, take a different "
        "route, or finish with what you have.",
    ])


def _repeat_fail_record(sess, tool, repeats, lane, signature=None):
    """Durable `repeat.failed_answered` event for a forgiven failed chain.

    Twin of `_repeat_record` (successful lane): the crossing leaves a
    queryable trace instead of a corpse. Fail-open: a trace must never
    break a turn. 2026-12-27: mechanically registers the autodebug entry
    too (deduped by signature slug) — the blocked-failed lane previously
    left only the event, depending on the model to file by hand.
    """
    try:
        from longrun.core import events as _events
        _events.publish("repeat.failed_answered",
                        session=(sess or {}).get("id"),
                        tool=tool, repeats=repeats, lane=lane)
    except Exception:  # noqa: BLE001 — a trace must never break a turn
        pass
    try:
        _register_failed_repeat_autodebug(
            (sess or {}).get("id") or "unknown", tool,
            signature or "%s|%s" % (tool, lane), int(repeats or 1))
    except Exception:  # noqa: BLE001 — registering must never break a turn
        pass


def _drain_inbound(sess, msgs, inject, on_event):
    """W1 — drain the typed SessionInbox at a STEP boundary and render by kind.

    ONE owner for "what an inbound event does to the loop": `user_msg`/`steer_add`
    is a steering user turn, `steer_redirect` REPLACES the directive, `handoff` is
    an observation (never a user bubble), `stop` arms the abort (+its reason).
    Steering is applied ONLY here — at a boundary between steps, never mid-tool.
    Returns the number of events applied.
    """
    from longrun.util import session_inbox as _ib
    from longrun.util import steering as _st
    sid = sess["id"]
    n = 0
    for ev in _ib.drain(sid, kinds=("user_msg", "steer_add", "steer_redirect",
                                    "handoff", "stop")):
        kind = str(ev.get("kind") or "")
        txt = str(ev.get("text") or "")
        n += 1
        if kind == "stop":
            _st.push_abort(sid, str((ev.get("payload") or {}).get("reason") or "stop"))
            continue
        if kind == "handoff":
            _from = str((ev.get("sender") or {}).get("id") or "a detached task")
            _body = "[handoff from %s] %s" % (_from, txt)
            # A4: the delegated job's STRUCTURED result rides the payload
            # (`jobs._notify` -> `_results_payload`), so the caller gets the
            # machine-readable worker output, not only the prose digest. Bounded
            # by the same cap a tool observation obeys; ONE renderer with the
            # run loop (`jobs.render_delegated_result`).
            _res = (ev.get("payload") or {}).get("result")
            if _res:
                from longrun.orchestrate.jobs import render_delegated_result
                _body += render_delegated_result(_res)
            inject(_body, "observation")
            continue
        # 2026-12-27: a steer queued by ANOTHER session carries its identity, so
        # the live `chat.steer` event names the sender instead of the WebUI
        # rendering it as the operator's own message ("YOU").
        _snd = ev.get("sender") or {}
        _snd_id = str(_snd.get("id") or "") if isinstance(_snd, dict) else ""
        # 2026-01-01 (operator: a message he did not type must never read as his
        # own): `_snd_id` used to ride ONLY the SSE event, so the CONTENT the
        # model reads (and the transcript row) still looked like an operator
        # steer. The identity now names itself in the text too — ONE derivation
        # (`util.provenance.stamp_sender`); the operator's own steer stays bare.
        _from = _steer_sender(_snd)
        if kind == "steer_redirect":
            msgs.append({"role": "user", "_steer_ctx": True, "content":
                         "[user redirect — REPLACE your current plan with this] " + _from + txt})
            on_event("chat.steer", session=sid, text=txt, applied=True, redirect=True,
                     sender=_snd_id, sender_session=_snd_id)
            continue
        msgs.append({"role": "user", "_steer_ctx": True, "content":
                     "[user steering — take it into account now] " + _from + txt})
        on_event("chat.steer", session=sid, text=txt, applied=True,
                 sender=_snd_id, sender_session=_snd_id)
    return n


def _plan_only_refusal(tool):
    """JAG-344: directive when a PLAN-ONLY turn tries to run a MUTATING tool.

    The master's planning turn may inspect the workspace (`fs.read`) and consult a
    skill (`skills`) but must NOT execute the teammates' work. Without this the model
    wrote the deliverable files itself and "verified" them, bypassing the team
    (observed live: the coordinator produced the whole KICKOFF PACKAGE in its plan
    turn). The tool is refused and the model is sent back to PLANNING.
    """
    return "\n".join([
        "SYSTEM (harness) — PLAN-ONLY turn: `%s` is NOT available while planning. "
        "It was NOT executed." % tool,
        "You are DECOMPOSING the goal for your team, not doing it. Allowed now: "
        "`fs.read` (inspect a file), `skills` (consult a skill) and your task list.",
        "Do this NOW: record the sub-tasks in your task list and END your reply with "
        "ONE bullet per teammate (agent id first, e.g. \"- A25: ...\"), putting "
        "\"(after AX)\" on any bullet that must WAIT for another agent.",
        "Do NOT write files and do NOT run commands — the workers execute them.",
    ])


def _open_plan_steps(sess):
    """How many plan nodes are still OPEN (todo/doing/blocked) for this session.

    JAG-87 ("verify before you finish", harness layer L7): the persistent plan is
    the execution state; a turn that ends with open steps and no explanation is a
    silent abandonment. Returns 0 when there is no plan at all.
    """
    try:
        from longrun.plan import taskgraph
        g = taskgraph.load(sess["id"])
        if not g or not g.get("nodes"):
            return 0
        nodes = taskgraph.plan_nodes(g)
        return sum(1 for n in nodes if n.get("status") in taskgraph.OPEN_STATUSES)
    except Exception:  # noqa: BLE001
        return 0


def _open_todo_brief(sess, limit=None):
    """JAG-271: the EXACT open steps (id + status + label) for a harness nudge.

    "mark the next step 'doing'" told the model nothing it could not guess, so it
    re-derived (and sometimes re-opened) the plan. The nudge must NAME what is left,
    by id (id-first) so the model can act on it directly. Returns (count, brief);
    brief is "(none …)" when the list is fully closed.
    """
    try:
        g = taskgraph.load(sess["id"])
        nodes = taskgraph.plan_nodes(g) or []
        opn = [n for n in nodes if n.get("status") in taskgraph.OPEN_STATUSES]
    except Exception:  # noqa: BLE001
        return 0, ""
    if limit is None:
        # 2026-12-05: the width is a config cap (`context.open_todo_brief_limit`), not a
        # literal — Settings ▸ Harness ▸ Turn budgets owns it.
        limit = OPEN_TODO_BRIEF_LIMIT
    if not nodes:
        return 0, "(none — the current plan is empty)"
    if not opn:
        return 0, "(none — every step is closed)"
    lines = ["  - %s [%s] %s" % (n.get("id"), n.get("status"), n.get("label", ""))
             for n in opn[:limit]]
    if len(opn) > limit:
        lines.append("  - … +%d more" % (len(opn) - limit))
    return len(opn), "\n".join(lines)


def _next_open_todo(sess):
    """The FIRST open step (id + label) — the one the nudge names, or None.

    2026-12-06: the nudge no longer re-dumps the list (the Harness state block
    already carries it); it names the step the model must act on next.
    """
    try:
        g = taskgraph.load(sess["id"])
        for n in taskgraph.plan_nodes(g) or []:
            if n.get("status") in taskgraph.OPEN_STATUSES:
                return n
    except Exception:  # noqa: BLE001 — a nudge must never break a turn
        return None
    return None


def _next_open_line(sess):
    """One line naming the FIRST open step, or "" when nothing is open.

    2026-12-06 (measured in session e29b47815bf3): the todo.write acknowledgement
    and both CONTINUE texts pasted `OPEN (N): …` while the same prompt already
    carried the list in the Harness state block — a second truth, five times in
    one turn. They now name the one step the model must act on next.
    """
    n = _next_open_todo(sess)
    if not n:
        return ""
    return "Do this one NEXT: %s [%s] %s\n" % (
        n.get("id"), n.get("status"), str(n.get("label") or "")[:120])


def _independent_open_nodes(nodes):
    """Open plan steps that can run TOGETHER: no `deps`/`parent` among open steps.

    2026-12-05: the fan-out directive needs a deterministic test of independence —
    the model's own plan already carries it (`deps` are node ids, `parent` is
    hierarchy). A chain (each step depends on the previous) returns ONE step at a
    time; an audit of N dimensions (no deps) returns N, which is what TRAE showed
    as parallel subagent cards. Pure: nodes in, nodes out; never raises.
    """
    nodes = nodes or []
    open_ids = {str(n.get("id")) for n in nodes
                if n.get("status") in taskgraph.OPEN_STATUSES}
    out = []
    for n in nodes:
        if n.get("status") not in taskgraph.OPEN_STATUSES:
            continue
        deps = {str(d) for d in (n.get("deps") or [])}
        parent = str(n.get("parent") or "")
        if (deps & open_ids) or (parent and parent in open_ids):
            continue
        out.append(n)
    return out


def _session_has_exclusive(sess):
    """True when THIS session holds the exclusive (`namespace.tool`) tools.

    2026-12-29 (autodebug 20261229-2235-architect-fanout-hint-...): the fan-out
    directive named a batch of subagents for EVERY session, so the Architect was
    told to spawn one child per step for work whose tools (`team.create`,
    `agent.create`, …) it already holds — N round trips that buy nothing, and a
    role-scoped child is clamped by `bind_authority` to its role's `tools` list
    and loses them outright. ONE gate, the existing one. Fail closed: an
    unreadable gate answers as a plain session.
    """
    sid = ""
    if isinstance(sess, dict):
        sid = str(sess.get("id") or "").strip()
    elif isinstance(sess, str):
        sid = sess.strip()
    if not sid:
        return False
    try:
        from longrun.agent import architect as _arch
        return bool(_arch.session_has_access(sid))
    except Exception:  # noqa: BLE001 — a broken gate must not reshape a hint
        return False


def _fanout_text(nodes, limit=None, sess=None):
    """The harness directive that turns INDEPENDENT open steps into ONE batch.

    The contract lives in the prompt (TASK_POLICY + CHAT_TOOL_PROMPT); this is the
    moment-specific push after a plan is written or a round is refilled — the
    measured gap was a model that wrote a 3-step audit plan and then ran the steps
    serially inside its own tool loop (0 subagents in the whole turn).
    """
    nodes = nodes or []
    if limit is None:
        # 2026-12-05: how many steps the directive names is a config cap
        # (`context.fanout_max_steps`) — Settings ▸ Harness ▸ Turn budgets owns it.
        limit = FANOUT_MAX_STEPS
    labels = [str(n.get("label") or "")[:120] for n in nodes[:limit]]
    shown = "; ".join(labels)
    if len(nodes) > len(labels):
        shown += "; … +%d more" % (len(nodes) - len(labels))
    if _session_has_exclusive(sess):
        # 2026-12-29: the steps of a session holding the EXCLUSIVE tools run as
        # TOOL calls it makes itself — the batch example must be that shape, not
        # a batch of subagents.
        return (
            "FAN-OUT — %d open step(s) are INDEPENDENT (%s). Do not serialize "
            "them: run them TOGETHER in ONE batch, DIRECTLY as tool calls from "
            "this session — it already holds the EXCLUSIVE tools (`namespace.tool`) "
            "these steps may need, so one child per step is a round trip that buys "
            "nothing (and a role-scoped child is clamped to its role's `tools` "
            "list). One item per step, each the tool call itself.\n"
            '{"action":"batch","calls":[{"action":"tool","tool":"<the tool of '
            'the first step>","args":{"<arg>":"<value>"}},{"action":"tool",'
            '"tool":"<the tool of the next step>","args":{"<arg>":"<value>"}}]}'
            % (len(nodes), shown))
    return (
        "FAN-OUT — %d open step(s) are INDEPENDENT (%s). Do not serialize them: run "
        "them TOGETHER in ONE batch, one subagent per step, instead of one round "
        "each. Each `aim` must be complete and self-contained (the child cannot see "
        "this conversation). Use role \"reviewer\" for code audits and \"researcher\" "
        "for source/web work.\n"
        '{"action":"batch","calls":[{"action":"subagent","aim":"<complete '
        'instruction for the first step>","role":"researcher"},{"action":"subagent",'
        '"aim":"<complete instruction for the next step>","role":"reviewer"}]}'
        % (len(nodes), shown))


def _plan_first_text(steps):
    """The ONE harness-granted round that asks for a plan instead of closing.

    keepgoing decides on the TASK LIST: with zero nodes it returns `goal_reached`
    even when the answer itself says the work is unfinished. This round converts
    the turn's remaining work into open nodes, which is what grants continuation.
    """
    return (
        "STOP — this turn has already made %d real tool call(s) with NO task list, "
        "so the harness cannot tell what is still missing and would have to close "
        "on an unverified answer (the failure this round prevents). Write the plan "
        "NOW with todo.write (2-8 steps, each work STILL TO DO; mark anything you "
        "already finished as done with its evidence), then continue from the first "
        "open step. Do not restart work you already did." % int(steps or 0))


def _nudge_open_todos(sess, errors=None, changed=None):
    """JAG-271: the post-update nudge — NAMES the exact steps still open (by id).

    Replaces the old generic "mark the next step 'doing'" which named nothing.
    JAG-449: `errors` carries the REASONS a close was REFUSED (e.g. a failed
    delegation). They were previously surfaced only in the tool CARD, so the
    model saw "STILL OPEN" but not WHY it could not close — it then flailed and
    the turn ended with the list open. The reasons now ride the nudge, so the
    model knows to retry the SAME close (the delegation marker is one-shot).

    2026-11-01: `changed` is the number of steps the call actually applied. A call
    that applied NOTHING must never open with "Noted — plan updated": the model in
    session b7329cccf94c read that as success six times and gave up on the tool.
    """
    on, _brief = _open_todo_brief(sess)
    _head = ("Nothing was applied — " if changed == 0
             else "Noted — plan updated (by id). ")
    _refused = ""
    if errors:
        _refused = ("\n! These updates were REFUSED — fix and retry EXACTLY these "
                    "steps (a refusal is one-shot: a corrected retry is accepted):\n! "
                    + "\n! ".join(str(e) for e in errors[:6]))
    if on:
        # 2026-12-06 (operator: harness messages "non devono duplicare ciò che già c'è"):
        # `state_block` re-shows the WHOLE task list in the very next user turn, so
        # re-dumping it here is a second copy — measured session `architect`: 21
        # nudges, eight of them repeating the same open list after a single status
        # change. Name the NEXT step by id (what the model must act on) and let the
        # Harness state block carry the list.
        _next = _next_open_todo(sess)
        _nl = ("%s [%s] %s" % (str(_next.get("id")), str(_next.get("status")),
                               str(_next.get("label") or "")[:120])
               if _next else "the first open step")
        return ("%s%d step(s) open — the full list is in your Harness state. "
                "Do this one NEXT: %s%s\n"
                "Mark it 'doing' before you start it, then 'done' with concrete "
                "evidence when it is really finished. Never redo a [x] step; close "
                "an unwanted one as 'superseded' WITH a reason."
                % (_head, on, _nl, _refused))
    try:
        _has_current_plan = bool(taskgraph.plan_nodes(
            taskgraph.load(sess["id"]) or {}))
    except Exception:  # noqa: BLE001
        _has_current_plan = False
    if not _has_current_plan:
        return ("There is no current task list. Continue from the user's request. "
                "If multiple steps remain, create them with todo.write before "
                "continuing." + _refused)
    return ("Noted — every step is now closed. If the user's request is fully answered, "
            "give the final plain-text answer now; otherwise say what still needs doing.")


def _close_todos_text(open_n, next_line):
    """JAG-402's forcing text — ONE owner for both stop paths (2026-11-15).

    A prose answer and an explicit `finish` are the same claim ("the work is
    done"), so they must face the same rejection wording; two copies would drift
    and the model would be told two different things by the same harness.

    2026-12-06: `next_line` names the FIRST open step; the FULL list already sits
    in the Harness state block, so re-pasting it here was a second truth.
    """
    return ("STOP — your final answer was REJECTED because your TASK LIST "
            "still has %d open step(s). You MUST close every step BEFORE "
            "you can answer the user. For each open step do ONE of: "
            "(a) mark it 'done' with the concrete evidence (the command "
            "you ran and its result); or (b) ONLY if it is PERMANENTLY "
            "unneeded, mark it 'superseded' with a SPECIFIC reason saying "
            "WHY. Use todo.update for EVERY open step — do not skip any. "
            "When the list is fully closed (0 open), your next message will "
            "be accepted as the final answer. If a step genuinely needs the "
            "OPERATOR's decision, call human.ask instead of closing it on a "
            "guess. The full list is in your Harness state. %s"
            % (open_n, next_line))


def _failed_delegation_gate(sess, close_rounds, close_max):
    """The CLOSE-path guard for an UNRESOLVED failed delegation (2026-12-14).

    The `done` guard (JAG-320) covers only the `todo.update` path: a step whose
    subagent FAILED cannot be closed `done`. But the model could still WALK AWAY —
    emit a final prose/`finish` answer and end the turn with the failed step left
    OPEN. That is the operator's live complaint ("why did architect finish the turn
    abruptly after a tool failure? that is NOT how this harness works!"): the child
    was truncated (`FAILED: SUBAGENT TRUNCATED`), the observation named the step as
    NOT done, and the turn closed anyway with the step dangling. This is the close
    path's twin of that guard.

    Within the SAME dedicated close budget as the generic forcing
    (`_close_todo_max`, reset each turn) the harness demands ONE of the three real
    outcomes — retry the delegation, do the work in-process, or mark the step
    blocked/superseded WITH a written reason. Past the bound it stops, but the stop
    carries the typed reason `delegation_failed` (never a silent `open_todos` or a
    bare `blocked`), so the operator SEES why. Bounded, never a loop.

    Pure read: the graph in, a verdict out; never raises. Returns
    ``{"open": [ids], "continue": bool, "reason": str|None}``.
    """
    try:
        g = taskgraph.load(sess["id"]) or {}
        bad = [n for n in taskgraph.plan_nodes(g)
               if n.get("status") in taskgraph.OPEN_STATUSES
               and isinstance(n.get("delegation"), dict)
               and n["delegation"].get("ok") is False]
    except Exception:  # noqa: BLE001 — the guard must never break a turn
        bad = []
    ids = [str(n.get("id")) for n in bad]
    if not bad:
        return {"open": [], "continue": False, "reason": None}
    if int(close_rounds) < int(close_max):
        return {"open": ids, "continue": True, "reason": "failed_delegation"}
    return {"open": ids, "continue": False, "reason": "delegation_failed"}


def _failed_delegation_text(ids, sess):
    """The harness demand when the turn tries to close over a FAILED delegation.

    Names the unresolved step(s) and the THREE real outcomes with evidence; the
    model may not simply stop. ONE owner, so the prose answer and the explicit
    `finish` face the same wording.
    """
    names = ", ".join(str(i) for i in (ids or []) if str(i).strip()) or "?"
    return ("STOP — a delegated subagent FAILED and its step is still OPEN (%s). "
            "That delegated step is NOT done, so the turn cannot close. Resolve it "
            "NOW with ONE of:\n"
            "(a) RETRY the delegation (call the subagent again, a longer try);\n"
            "(b) do the work YOURSELF with your own tools, then mark the step "
            "'done' with the concrete evidence; or\n"
            "(c) mark the step 'blocked' (or 'superseded') WITH a written reason "
            "saying WHY it cannot proceed — an unexplained block is NOT accepted. "
            "Then deliver the final answer. %s" % (names, _next_open_line(sess)))


def _goal_resend_tail(session_id):
    """The goal, verbatim, as the FINAL lines of a continue instruction.

    2026-12-08 (operator: *"resent goal the final step when saying to continue"*).
    A continuation used to say only "N task(s) are still OPEN" — an instruction
    about the LIST, with the objective itself wherever the transcript happened to
    leave it. After a compaction that is the summary's paraphrase, and after a
    long turn it is dozens of messages back: the model is told to keep working
    without being told what for. The last thing it reads before answering is the
    goal, so the tail is where the goal belongs.

    Empty ("") when the session has no goal, so an ordinary turn pays nothing.
    """
    pin = _goal_pin_text(session_id)
    return ("\n\n" + pin) if pin else ""


def _goal_unverified_nudge(sess: dict) -> str:
    """The plan is COMPLETE and the independent check still refuses: close the gap.

    2026-12-12 (operator, turn footer: "⚠ goal not verified · 52 rounds · 40 steps ·
    2.73M tok … you shall not stop with goal not verified … BY DESIGN"). The turn used
    to end the moment the plan closed without a verdict, so the operator paid for the
    whole turn and got a badge. The gaps themselves are already injected by
    `_goal_block`; this text says what to DO with them.
    """
    missing = []
    try:
        from longrun.plan import goal as goal_mod
        st = goal_mod.status(sess["id"]) or {}
        missing = [str(m) for m in ((st.get("verification") or {}).get("missing") or [])
                   if str(m).strip()]
    except Exception:  # noqa: BLE001 — a nudge can never break the turn
        missing = []
    head = (
        "GOAL NOT VERIFIED — the task list is COMPLETE but the harness's INDEPENDENT "
        "check did not pass, so the goal is NOT done. Do not restate that the work is "
        "finished and do not end the turn on this badge."
    )
    if missing:
        return (head + " Close exactly these gap(s), then re-run the check:\n- "
                + "\n- ".join(m[:300] for m in missing[:5]))
    return (head + " Re-run the independent check, read what it could not confirm, "
            "and close that gap with evidence.")


def _no_progress_recovery_text(sess: dict) -> str:
    """2026-12-29 (operator): a fact-free/stale stop with OPEN steps auto-continues.

    The turn does NOT close: counters are reset by the caller and this nudge
    names the spin so the next round changes strategy instead of repeating
    the identical call. Bounded by keepgoing `no_progress_recoveries`.
    """
    try:
        graph = taskgraph.load(sess["id"]) or {}
        open_nodes = [n for n in taskgraph.plan_nodes(graph)
                      if n.get("status") in taskgraph.OPEN_STATUSES]
        n_open = len(open_nodes)
    except Exception:  # noqa: BLE001
        n_open = 0
    if n_open:
        return (
            "NO_PROGRESS RECOVERY — the last rounds produced no new fact (identical "
            "re-reads / re-polls), so instead of closing the turn the harness "
            "auto-continues: %d task(s) are still OPEN. Change strategy NOW: do not "
            "re-emit the same call; take the named next call for the current step "
            "(mark it doing, act, mark done with evidence), or split/block the "
            "step with the exact blocker. Closing with steps open is not an option."
            % n_open)
    return (
        "NO_PROGRESS RECOVERY — the last rounds produced no new fact (identical "
        "re-reads / re-polls / refused repeats), so instead of closing the turn "
        "the harness auto-continues. Change strategy NOW: do not re-emit the "
        "same call — take the named next call for the request (if it needs "
        "several steps, todo.write them first), or deliver the final result "
        "in plain prose if the work is actually done.")


def _goal_recovery_nudge(sess: dict, stale: bool = False) -> str:
    """Keep an explicit goal active until its current plan has evidence."""
    graph = taskgraph.load(sess["id"]) or {}
    nodes = taskgraph.plan_nodes(graph)
    open_nodes = [n for n in nodes if n.get("status") in taskgraph.OPEN_STATUSES]
    if not nodes:
        text = (
            "GOAL INCOMPLETE — no task plan exists yet. Do not answer or emit a "
            "deliverable. First call todo.write with concrete steps for the goal, "
            "then execute them and close them with evidence."
        )
    elif open_nodes:
        text = (
            "GOAL INCOMPLETE — %d task(s) remain open. Do not answer or emit a "
            "deliverable yet. Continue with the next open step, verify its result, "
            "and mark it done with concrete evidence. If no safe path remains, mark "
            "the exact step blocked and state the blocker."
        ) % len(open_nodes)
    else:
        text = (
            "GOAL INCOMPLETE — the current plan has no evidence-backed completed "
            "work. Do not claim success. Re-plan actionable steps for the original "
            "goal, then execute and verify them."
        )
    if stale:
        text += (
            "\nThe last round made no progress. Change strategy; do not repeat the "
            "same response or tool call."
        )
    # 2026-12-08: the goal is the LAST thing this continuation says, so the model
    # cannot keep working toward a list whose purpose it no longer holds.
    return text + _goal_resend_tail(sess.get("id"))


# JAG-88: per-session counter for offloaded observation files (001_, 002_, ...).
_OFFLOAD_SEQ = {}
_OFFLOAD_HEAD = ctx_limits.get("offload_head")
_OFFLOAD_TAIL = ctx_limits.get("offload_tail")
# 2026-12-11: the read-back window bounds are CONFIG values (no literal in Python).
# `_OFFLOAD_WIN_MAX` is generous on purpose (operator: "i dont like tight limits") —
# the window is already sized to FIT `tool_obs_limit` at the payload's own line
# density, so a higher ceiling only means FEWER read-back round trips.
_OFFLOAD_WIN_MIN = ctx_limits.get("offload_window_min")
_OFFLOAD_WIN_MAX = ctx_limits.get("offload_window_max")


def _clean_offload(text):
    """Strip the observation wrapper so an offload file holds the RAW payload.

    The chat loop passes the observation RENDER (``[tool] exit=… backend=…
    sandboxed=…`` followed by a ``stdout:``/``content:`` body), not the raw result.
    Writing THAT to the file meant the agent, reading it back with fs.read, saw a
    nested ``[tool] exit=…`` header instead of the data (and reading THAT file
    nested it a level deeper). Keep only the payload so a read-back is the same
    text the tool actually emitted.
    """
    t = str(text or "")
    if "\n" in t:
        head, _, rest = t.partition("\n")
        if re.match(r"^\[[^\]]*\] exit=", head):
            t = rest
    for prefix in ("stdout: ", "content: ", "stderr: "):
        if t.startswith(prefix):
            t = t[len(prefix):]
            break
    return t


def _readable_offload_text(clean):
    """Return the text to write for an offload, readable on disk.

    A single LONG line (e.g. a 33k-char minified JSON `evolve.review` result)
    is intact on disk but looks truncated in an editor and cannot be read
    back by line. Pretty-print it when it is JSON (lossless round-trip:
    ``json.loads`` of the file equals the original object); otherwise
    hard-wrap at 200 chars (removing the inserted newlines restores the
    exact payload). Multi-line payloads are returned byte-identical — a
    reader may expect them raw, and reformatting them would change data.
    """
    if "\n" in clean or len(clean) <= 2000:
        return clean
    try:
        obj = json.loads(clean)
    except Exception:  # noqa: BLE001 — not JSON; fall through to wrapping
        obj = None
    if isinstance(obj, (dict, list)):
        pretty = json.dumps(obj, indent=2, ensure_ascii=False)
        if "\n" in pretty:
            return pretty
        clean = pretty
    return "\n".join(clean[i:i + 200] for i in range(0, len(clean), 200))


def offload_observation(sess, tool, text, tail=None):
    """JAG-88 (harness layer L2 — context budgeting): keep big tool outputs OUT
    of the model's context but NEVER lose them.

    The chat loop used to hard-truncate every observation to 4000 chars: a big
    web page, a log dump or a `find` over a tree was silently cut and the tail
    was LOST to the model (and it could not recover it). Now an oversized
    observation is written verbatim to data/offload/<session>/ and the model
    receives a compact reference — size, line count, path, a head+tail preview,
    and the exact call to read the rest (fs.read / shell grep). The context
    stays bounded; nothing is discarded.

    `tail` is the closing line. The chat wording is the default; the agent RUN
    loop passes its own (`api_v02._RUN_OBS_TAIL`) because "answer the user"
    is not the next step of a headless run.
    """
    tail = ("\nNow answer the user in plain text, or call another tool."
            if tail is None else str(tail))
    clean = _clean_offload(text)
    n = len(clean)
    seq = _OFFLOAD_SEQ.get(sess["id"], 0) + 1
    _OFFLOAD_SEQ[sess["id"]] = seq
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(tool))[:40] or "tool"
    fallback = ("Observation for tool %s:\n%s%s"
                % (tool, clean[:CHAT_TOOL_OBS_LIMIT], tail))
    written = _readable_offload_text(clean)
    try:
        outdir = os.path.join(DATA_DIR, "offload", sess["id"])
        os.makedirs(outdir, exist_ok=True)
        path = os.path.join(outdir, "%03d_%s.txt" % (seq, safe))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(written)
    except Exception:  # noqa: BLE001 — offload must never kill the turn
        return fallback
    # 725f250ea9e0: the offload dir is a store, so its WRITER bounds it — the same rule as
    # every other store in this harness. Measured 2026-11-14: 158 session folders,
    # 32 MB and nothing had ever removed a file. Exact and cheap: it lists this
    # session's own folder, and only unlinks what is over `offload_keep_files` or
    # older than `offload_keep_days`.
    try:
        from longrun.memory import stores as _stores
        _stores.prune_offload(session_id=sess["id"])
    except Exception:  # noqa: BLE001 — a sweep must never kill the turn
        pass
    lines = written.count("\n") + 1
    head = clean[:_OFFLOAD_HEAD]
    # The window a read-back may ask for must FIT the observation budget, or the
    # read comes back oversized and is offloaded AGAIN: the note telling the model
    # how to recover would then loop and the model would never see the file.
    # Measured 2026-12-06 on this repo: a fixed 400-line window is 13 005 chars of
    # `agent.py` against a `context.tool_obs_limit` of 6000, so two consecutive
    # read-backs were each re-offloaded. The density of THIS payload is known
    # here, so the window is derived from it instead of guessed. The two bounds are
    # `context.offload_window_min`/`_max` (config, WebUI-settable) — no literal.
    _density = max(1, int(round(float(n) / max(1, lines))))
    _window = max(_OFFLOAD_WIN_MIN, min(_OFFLOAD_WIN_MAX, CHAT_TOOL_OBS_LIMIT // _density))
    # Round 108 (arXiv:2611.19056): a head+tail preview can hide the only
    # decisive line — an `ERROR:`/`exit=1` in the middle of a build log — and the
    # model then reports success it never observed. The old preview shape is
    # kept (tests pin it) and the decisive lines are appended explicitly.
    if lines == 1:
        # 2026-12-30 (operator, session telegram): a payload with NO line break
        # (one huge JSON line — exactly what THIS reference becomes when read
        # back, a minified bundle, a one-line log) has NO line to resume from:
        # `start_line`/`end_line` cannot move, so every read returned the SAME
        # bytes and the file looked truncated though it was complete on disk.
        # `fs.read` accepts `start_byte`, a BYTE offset that always advances, so
        # the recovery call is spelled in bytes (never a `start_line` window).
        ref = (
            "Observation for tool %s: output is LARGE (%d chars, one line) and was "
            "saved to a file so it does not flood your context.\n"
            "FULL OUTPUT FILE: %s\n"
            "It has NO line breaks, so read it back by BYTE offset: "
            "{\"action\":\"tool\",\"tool\":\"fs.read\",\"args\":{\"path\":\"%s\"}}, "
            "then continue from the first byte you have not seen — the reply names "
            "the exact start_byte, e.g. "
            "{\"action\":\"tool\",\"tool\":\"fs.read\",\"args\":{\"path\":\"%s\","
            "\"start_byte\":<next>}} (one huge fs.read would only be offloaded "
            "again; the shell is scoped to the session workspace and this file is "
            "outside it).\n"
            "Preview — first %d chars:\n%s\n"
            % (tool, n, path, path, path, min(_OFFLOAD_HEAD, n), head))
    else:
        ref = (
            "Observation for tool %s: output is LARGE (%d chars, %d lines) and was "
            "saved to a file so it does not flood your context.\n"
            "FULL OUTPUT FILE: %s\n"
            "Read it back in WINDOWS so each reply stays inside the observation limit: "
            "{\"action\":\"tool\",\"tool\":\"fs.read\",\"args\":{\"path\":\"%s\","
            "\"start_line\":1,\"end_line\":%d}}, then continue from the first line you "
            "have not seen (one huge fs.read would only be offloaded again; the shell is "
            "scoped to the session workspace and this file is outside it).\n"
            "Preview — first %d chars:\n%s\n"
            % (tool, n, lines, path, path, _window, min(_OFFLOAD_HEAD, n), head))
    if n > _OFFLOAD_HEAD + _OFFLOAD_TAIL:
        ref += "...\nPreview — last %d chars:\n%s\n" % (_OFFLOAD_TAIL,
                                                       clean[-_OFFLOAD_TAIL:])
    from longrun.harness import observation as _obs
    dec = _obs.decisive_block(clean)
    if dec:
        ref += "Decisive lines (kept in full):\n%s\n" % dec
    # 2026-12-11: the SAME output is ALSO appended verbatim to the session's lossless
    # history log (`stores.append_history_log`), and `context action=grep` searches
    # that log with a regex in ONE call (index-free, arXiv:2611.25123). The note used
    # to name ONLY the fs.read window walk, so locating one line in a big output cost
    # N round-trips when a single search would do. Gated on the log's per-entry cap:
    # above it the log truncates and the file is the only complete copy, so naming
    # grep would over-promise.
    try:
        from longrun.memory.stores import HISTORY_LOG_ENTRY_MAX as _log_cap
        if n <= int(_log_cap):
            ref += ("To FIND a line instead of reading it all, ONE call searches this "
                    "session's history log, which holds this output verbatim: "
                    '{"action":"tool","tool":"context","args":{"action":"grep",'
                    '"pattern":"<regex>"}} — add "count":true to only count matches.\n')
    except Exception:  # noqa: BLE001 — a recovery hint must never kill the turn
        pass
    return ref + tail


def _fit_batch_observations(results, limit, offload):
    """Hand each batched result to the model WHOLE, inside one shared budget.

    Returns `[(result, observation_text)]` in the order the model asked. A result
    that no longer fits is not shortened: `offload(tool, text)` writes it out in
    full and returns a reference the model can follow. Two rules make this safe:

    * no observation is ever cut silently — a truncated file reads as a complete
      one, which is how a 5 KB CSV "became" 10 rows when it had 12;
    * the budget is shared, not per-call, so a batch cannot multiply the context.
    """
    fitted, used = [], 0
    for r in results or []:
        obs = str(r.get("obs") or "")
        if used + len(obs) > limit:
            try:
                obs = str(offload(str(r.get("tool") or "tool"), obs))
            except Exception:  # noqa: BLE001 — a reference must never sink the batch
                obs = "[%s: %d chars, could not be written to a file]" % (
                    r.get("tool"), len(obs))
        used += len(obs)
        fitted.append((r, obs))
    return fitted


def _chat_tool_call(act, av02):
    """Accept the canonical {"action":"tool","tool":X,"args":{...}} and the
    model's frequent variant {"action":X,"args":{...}} when X is a real tool
    name. Returns (tool, args) or None.

    2026-12-09 (architect, BATCH lane): `normalize_action` decodes the provider
    WIRE spelling `ns__action` -> `ns.action` for the TOP-LEVEL call, but a
    `batch` item never reaches that normaliser — `_apply_chat_batch` hands it
    straight to this function. A model that has SEEN the native tool list echoes
    the wire form back (`job__dispatch`, `evolve__create`, `harness__status`),
    and the name check missed it, so the item bounced as "batch item is not a
    valid tool call" and cost a whole model round-trip (measured: 3 wire names
    over 10 batch items, plus a live `job__dispatch` pair in session architect).
    Decode HERE — the ONE place both the single-call lane and the batch lane
    resolve a tool — so ONE spelling rule covers both dialects, exactly as the
    top-level path already does. The decode is conservative: `_decode_wire_tool`
    rewrites only a name the live catalogue resolves, so an MCP `server__tool`
    is never invented into a real tool."""
    if not isinstance(act, dict):
        return None
    try:
        names = set(av02.registry.tool_names())
    except Exception:  # noqa: BLE001
        return None

    def _wire(name):
        # A name the catalogue already knows is returned untouched; otherwise
        # the `ns__action` wire form is decoded (never a hallucination).
        if not isinstance(name, str) or name in names:
            return name
        return _decode_wire_tool(name)

    tool = _wire(act.get("tool"))
    if tool not in names:
        tool = _wire(act.get("action"))
    if tool not in names:
        return None
    args = action_args(act.get("args"))
    for k in ("command", "path", "content", "url"):
        if k in act and k not in args:
            args[k] = act[k]
    return str(tool), av02.normalize_tool_args(tool, args)


def _card_tool_name(tool, args=None):
    """The tool name a chat card / SSE event shows: the CANONICAL one.

    JAG-535: `normalize_action` deliberately preserves the model's own spelling
    (locked by 05310d847a73/d6c5f4fc8eac), so a legacy `self` + {"action":"info"} reached the chat
    as a bare `self` while the registry advertises `self.info` — one tool under two
    names. The parser keeps the request intact; the CARD and the executor speak the
    canonical dotted name. Fail-safe: any error returns the original name.
    """
    try:
        from longrun.tools import registry as _reg
        return str(_reg.canonical_name(tool, args) or tool)
    except Exception:  # noqa: BLE001 — a naming nicety must never drop an event
        return tool


def _effect_trace(sess, limit=200):
    """The session's recent tool cards in the run-trace shape effect typing reads.

    Round 119: the chat path goes through `gated_call`, which has no in-memory
    trace. The persisted cards carry tool + args + ok, which is all
    `effect_types.escalation` needs to recognise an exact repeat. Round 116: they
    also carry `exit_code` and the error text, which is what tells the recovery
    adjudication an ambiguous outcome (a timeout/kill) from an explicit
    rejection. Bounded to the last `limit` cards so a long session does not pay a
    full-history scan per call.
    """
    rows = []
    for card in ((sess or {}).get("tool_cards") or [])[-limit:]:
        if not isinstance(card, dict) or not card.get("tool"):
            continue
        raw = card.get("args")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                raw = {}
        rows.append({"action": "tool", "tool": card.get("tool"),
                     "args": raw if isinstance(raw, dict) else {},
                     "tool_result": {"ok": card.get("ok"),
                                     "exit_code": card.get("exit_code"),
                                     "stderr": card.get("error") or ""}})
    return rows


def _card_args(tool, args):
    """The args a chat card shows: a copy WITHOUT the redundant `action` selector.

    JAG-536: once the card's name is canonical the `action` field that merely
    SELECTED that subtool is an echo — the chat showed `self.sj` together with
    `{"action":"sj"}`. It is dropped only when the canonical name was BUILT from it:
    a plain tool (`fs.read`), a genuine sub-action, or a bag call whose `action` is
    not a canonical subtool are returned untouched. The executor keeps the original
    args (this is a DISPLAY copy), so nothing about the call changes.
    """
    if not isinstance(args, dict) or "action" not in args:
        return args
    try:
        from longrun.tools import registry as _reg
        act = str(args.get("action") or "").strip()
        base = str(tool or "").strip()
        if act and base and ("%s.%s" % (base, act)) == _reg.canonical_name(base, args):
            out = dict(args)
            out.pop("action", None)
            return out
    except Exception:  # noqa: BLE001 — a naming nicety must never drop an event
        pass
    return args


def apply_chat_todos(sess, act, on_event, node=None, after=None, say=None):
    """Harness action `write_todos`: persist the model-authored todo list.

    The chat loop is the ONLY writer of the task list (no separate planner
    call): when the model emits `{"action":"todo.write","todos":[...]}` we map
    it onto the session graph, publish a normal tool.call/tool.result pair so
    the app renders an inline card, and let the model continue.

    Returns ``(added, error)``; ``error`` is non-empty for a REFUSED call (an empty
    payload), mirroring ``_apply_chat_todo_updates`` which already answers
    ``(changed, errors)``.
    """
    try:
        graph = taskgraph.ensure(sess["id"], session_id=sess["id"])
        todos = act.get("todos")
        if isinstance(todos, str):
            todos, _ = taskgraph.parse_todos(todos)
        todo_args = {"todos": todos if isinstance(todos, list) else []}
        on_event("tool.call", session=sess["id"], tool="todo.write", args=todo_args,
                 inline=True, say=(say or None))
        # 2026-12-16 (session c3481bce7b5c): the mirror of the `todo.update`
        # empty-steps refusal. Measured 76 calls of `todo.write {"todos": []}` in
        # two sessions, EVERY one answered ok=True "+0 node(s)" plus a nudge reading
        # "Task list saved (0 new step(s))" — the model got POSITIVE feedback for a
        # void call and kept re-issuing it while the plan never changed. A no-op is
        # a REFUSAL here too, and the refusal names the payload to send.
        if not isinstance(todos, list) or not todos:
            _err = ("todo.write received an EMPTY `todos` list — nothing was saved. "
                    "Send {\"action\":\"todo.write\",\"todos\":[{\"label\":"
                    "\"<step>\",\"deps\":[]}]} with 2-8 steps of work STILL TO DO.")
            on_event("tool.result", session=sess["id"], tool="todo.write", ok=False,
                     exit_code=1, backend="harness", args=todo_args, output="",
                     stderr=_err, summary="error")
            persist_tool_card(sess, "todo.write", False, args=todo_args, error=_err,
                              backend="harness", node=node, after=after,
                              say=(say or None))
            return 0, _err
        # JAG-177: a new plan REPLACES the previous OPEN plan — cancel the open
        # steps the model did NOT keep, so re-planning never accumulates a wall of
        # obsolete, overlapping steps (session `test`: 27 nodes from 3 re-plans).
        # `done`/`cancelled` history is preserved.
        _labels = []
        for _t in (todos or []):
            _l = _t if isinstance(_t, str) else (_t.get("label") or _t.get("title")
                                                 or _t.get("task"))
            if _l:
                _labels.append(_l)
        if _labels:
            for _cid in taskgraph.supersede_open(graph, _labels):
                _n = taskgraph.find(graph, node_id=_cid)
                if _n:
                    on_event("graph.node.updated", session=sess["id"], node=_n,
                             index=graph["nodes"].index(_n),
                             total=len(graph["nodes"]), changes=["status"])
        base = len(graph.get("nodes", []))
        # JAG-466: hand `apply_write_todos` the MODEL's list UNFILTERED (with
        # `skip_existing`) so a `deps` index keeps pointing at the step the model
        # meant. Pre-filtering with `_missing()` shifted the positions and the
        # dependency was silently dropped or retargeted.
        added = taskgraph.apply_write_todos(graph, todos or [], skip_existing=True)
        total = len(graph.get("nodes", []))
        # surface each node on the chat stream too, so the app renders the list
        # live (apply_write_todos only fans out on the global feed).
        for i, _nd in enumerate(added):
            on_event("graph.node.added", session=sess["id"], node=_nd,
                     index=base + i, total=total)
        # JAG-116: the card must show in AND out, not an empty body.
        # JAG-269: show the CURRENT plan with each node's ID + any close reason
        # (id-first addressing: the model learns the ids here and reuses them).
        out = "\n".join(
            "- [%s] %s %s%s" % (
                n.get("status", "open"), n.get("id", ""), n.get("label", ""),
                ("  (%s: %s)" % (n.get("status"), n.get("reason"))
                 if n.get("reason") else ""))
            for n in taskgraph.plan_nodes(graph))
        on_event("tool.result", session=sess["id"], tool="todo.write", ok=True,
                 exit_code=0, backend="harness", args=todo_args,
                 output=out[:2000] or ("+%d node(s)" % len(added)),
                 summary="task list: %d node(s), +%d" % (total, len(added)))
        # JAG-190: persist the card so a reload rebuilds it (harness-action cards
        # were streamed live but never stored, so they vanished on refresh).
        persist_tool_card(sess, "todo.write", True, args=todo_args,
                          result=out[:2000] or ("+%d node(s)" % len(added)),
                          exit_code=0, backend="harness", node=node, after=after,
                          say=(say or None))
        return len(added), ""
    except Exception as e:  # noqa: BLE001 — the task list must never break chat
        try:
            on_event("tool.result", session=sess["id"], tool="todo.write",
                     ok=False, backend="harness", stderr=str(e)[:200])
            persist_tool_card(sess, "todo.write", False, error=str(e)[:200],
                              backend="harness", node=node, after=after,
                              say=(say or None))
        except Exception:  # noqa: BLE001
            pass
        return 0, str(e)[:200]


def _resolve_graph_node(graph, step):
    """Locate a node by id, label or 0-based index (JAG-75).

    JAG-196: the model's `update_todos` uses 0-based indices / labels into ITS
    CURRENT list. Since JAG-194 keeps every plan's nodes in the graph, resolving
    against the whole node list made index 0 hit an OLD plan's node — the current
    plan never advanced ("All steps complete" vs "4 open" deadlock). Resolve
    labels/indices against the CURRENT plan only; ids stay globally unique.

    JAG-466: the list the model actually SEES in the always-on 'Harness state'
    block (and in the nudge) is `render_todos(compact=True)` — the OPEN steps of the
    current plan. Resolving an index against the FULL current plan therefore
    drifted as soon as an earlier step was closed: `{"index": 0}` re-opened a DONE
    step as `doing` instead of touching the first open one. Prefer the OPEN list,
    then fall back to the full plan (no open steps, or an index that only fits it).
    """
    nodes = taskgraph.plan_nodes(graph)
    node = None
    if step.get("id") is not None:
        found = taskgraph.find(graph, node_id=str(step["id"]))
        if found and any(n.get("id") == found.get("id") for n in nodes):
            node = found
    if node is None and step.get("label"):
        _lbl = str(step["label"]).strip().lower()
        for _n in nodes:
            if str(_n.get("label", "")).strip().lower() == _lbl:
                node = _n
                break
    if node is None and step.get("index") is not None:
        try:
            i = int(step["index"])
        except (TypeError, ValueError):
            return None
        _visible = [n for n in nodes if n.get("status") in taskgraph.OPEN_STATUSES]
        if 0 <= i < len(_visible):
            node = _visible[i]
        elif 0 <= i < len(nodes):
            node = nodes[i]
    return node


def _missing_step_hint(graph):
    """What the model can address instead, when a step id/label/index does not resolve.

    Round 33, measured 2026-11-18 over the live store: `todo.update` answered
    `step 'n1' not found` in 2 cards / 2 sessions and neither recovered — one of
    them was the FIRST card of its session, i.e. the model addressed `n1` before
    any plan existed. The observation already renders the whole list, but the
    refusal line itself said nothing, so the retry guessed again. Same rule as the
    argument contract (round 30): the refusal names what is REAL — the open ids, or
    the writer to use when there is no plan yet.
    """
    try:
        nodes = taskgraph.plan_nodes(graph)
    except Exception:  # noqa: BLE001 — a hint must never break the update
        return ""
    if not nodes:
        return (' — this session has no plan yet: write the steps first with '
                '{"action":"todo.write","todos":[{"label":"<step>","deps":[],"why":"<why this step is needed>"}]}')
    open_ids = [str(n.get("id")) for n in nodes
                if n.get("status") in taskgraph.OPEN_STATUSES]
    ids = open_ids or [str(n.get("id")) for n in nodes]
    more = len(ids) - 6
    return (" — %s %s%s (or use `index` for the position in the OPEN list)"
            % ("the open steps are" if open_ids else "the steps are",
               ", ".join(ids[:6]), (" +%d more" % more) if more > 0 else ""))


def _apply_chat_todo_updates(sess, act, on_event, node=None, after=None, say=None):
    """Harness action `update_todos`: the MODEL advances its own plan (JAG-75).

    `{"action":"todo.update","steps":[{"index":0,"status":"doing"}]}` marks a
    step in progress; `{"status":"done","evidence":"..."}` completes it (evidence
    is mandatory — same rule as the API). This is what let the graph advance on
    its own: before, only the UI/API could move a node.
    """
    try:
        graph = taskgraph.ensure(sess["id"], session_id=sess["id"])
        steps = act.get("steps") or act.get("todos") or []
        if isinstance(steps, dict):
            steps = [steps]
        if isinstance(steps, str):
            # A payload that reached us still JSON-encoded (a markup parameter with no
            # `string="false"`): decode it instead of dropping it.
            try:
                steps = json.loads(steps)
            except (TypeError, ValueError):
                steps = []
        if not isinstance(steps, list):
            steps = []
        on_event("tool.call", session=sess["id"], tool="todo.update",
                 args={"steps": steps}, inline=True, say=(say or None))
        changed = []
        # JAG-269: reasons/misses are surfaced (not swallowed) so the model learns
        # WHY a close was rejected instead of silently seeing "0/N updated".
        errors = []
        # 2026-11-01 (session b7329cccf94c): an EMPTY step list used to answer
        # ok=True/exit=0 "plan updated" while nothing changed. The model retried six
        # times (by id and by index), concluded the tool was broken and parked the
        # whole session on a HUMAN-IN-THE-LOOP question. A no-op is a REFUSAL.
        if not steps:
            errors.append(
                "no steps received — this call changed nothing. Send "
                '{"action":"todo.update","steps":[{"id":"n123","status":'
                '"doing|done|blocked","evidence":"what was produced/verified"}]} '
                "(or use `index` for the position in the OPEN list).")
        for step in steps:
            if not isinstance(step, dict):
                continue
            _ref = step.get("id") or step.get("label") or step.get("index")
            _nd = _resolve_graph_node(graph, step)
            if _nd is None:
                errors.append("step %r not found%s" % (_ref, _missing_step_hint(graph)))
                continue
            _raw_status = str(step.get("status") or "").strip()
            status = taskgraph.normalize_status(_raw_status)
            ev = step.get("evidence")
            if not status and _raw_status:
                errors.append(
                    "step %s: bad status %r (accepted: %s)"
                    % (_nd["id"], _raw_status, "|".join(taskgraph.STATUSES)))
                continue
            # 2026-10-31: a step may carry ONLY evidence/sources (the model
            # attaching proof to a step it is not moving). The old code read that
            # as `status == ""` and refused the whole call with "bad status ''" —
            # measured in 3 of 3 kept benchmark sessions, where the sources the
            # model had collected were silently thrown away.
            _partial = bool(ev or step.get("sources") or step.get("reason")
                            or step.get("label"))
            if not status and not _partial:
                errors.append(
                    "step %s: nothing to update — give a status (%s) or "
                    "evidence/sources for it."
                    % (_nd["id"], "|".join(taskgraph.STATUSES)))
                continue
            try:
                if status == "done":
                    # JAG-431r4b: require evidence — `complete_node` substitutes
                    # "completed by agent" for a missing one, which silently accepted
                    # evidence-free closes and defeated the documented contract
                    # ("done REQUIRES evidence", same rule as update_node/the API).
                    if not ev and not (_nd.get("evidence") or _nd.get("evidences")):
                        errors.append(
                            "step %s: refusing 'done' without evidence — state WHAT "
                            "was produced/verified (file, test result, command output)."
                            % _nd["id"])
                        continue
                    # JAG-320: refuse a `done` that contradicts a FAILED delegation on
                    # THIS step. Observed live: three subagents timed out for a step,
                    # then the model closed it as done with invented evidence. The
                    # marker is durable (stored on the node) so the guard still fires
                    # hours later / after a restart — a short timer missed it (the real
                    # claim came ~8.6h after the failure). The refusal is ONE-SHOT: the
                    # marker is consumed, so a genuine retry or a self-completed step
                    # is never blocked forever.
                    _fail = _nd.get("delegation")
                    if isinstance(_fail, dict) and _fail.get("ok") is False:
                        errors.append(
                            "step %s: refusing 'done' — its delegated subagent FAILED "
                            "(%s); retry the delegation or do the work yourself, then "
                            "close it again."
                            % (_nd["id"], str(_fail.get("error") or "error")[:120]))
                        try:
                            taskgraph.clear_delegation(graph, _nd["id"])
                        except Exception:  # noqa: BLE001
                            pass
                        continue
                    _ok, _rep, _obs = plan_verify.closeout_gate(
                        _nd, workspace=chat_workspace(sess), run_id=sess["id"])
                    if not _ok:
                        errors.append(
                            "step %s: refusing 'done' — closeout verification %s. %s"
                            % (_nd["id"],
                               "did not pass" if _rep.get("ran") else "cannot run",
                               str(_rep.get("error") or _rep.get("output") or "")[-500:]))
                        continue
                    _ev = ev
                    if _obs:
                        # The command ran and passed: that IS the environment proof.
                        _obs_entry = {
                            "ts": round(time.time(), 3), "observed": True,
                            "text": "closeout verification green: %s"
                                    % (plan_verify.cfg().get("command") or "")}
                        _ev = (list(ev) + [_obs_entry] if isinstance(ev, list)
                               else ([{"ts": round(time.time(), 3), "text": str(ev)},
                                      _obs_entry] if ev else [_obs_entry]))
                    elif _rep.get("unavailable") or _rep.get("tainted"):
                        # 120fe6d79578: the step closes on the model's claim, and the plan
                        # SAYS so. A silent close here is how "done" stopped meaning
                        # anything; an entry with `observed: False` is the honest
                        # third state between verified and refused.
                        _unv = {"ts": round(time.time(), 3), "observed": False,
                                "unverified": True,
                                "text": "UNVERIFIED — %s" % (
                                    _rep.get("error")
                                    or "no verification was possible")}
                        _ev = (list(ev) + [_unv] if isinstance(ev, list)
                               else ([{"ts": round(time.time(), 3), "text": str(ev)},
                                      _unv] if ev else [_unv]))
                    _nd = taskgraph.complete_node(
                        graph, node_id=_nd["id"], evidence=_ev, source="model:update_todos",
                        sources=(step.get("sources") or step.get("source_refs")))
                elif status:
                    _nd = taskgraph.update_node(
                        graph, _nd["id"], status=status, evidence=ev,
                        reason=step.get("reason"), why=step.get("why"),
                        source="model:update_todos",
                        sources=(step.get("sources") or step.get("source_refs")))
                else:
                    # Partial update: proof/links/reason WITHOUT moving the step.
                    # `update_node` only stores evidence ENTRIES, so a step that
                    # carries sources but no sentence still needs one: the link IS
                    # the evidence the model collected.
                    _srcs = step.get("sources") or step.get("source_refs")
                    _ev_partial = ev or ("sources attached" if _srcs else None)
                    _nd = taskgraph.update_node(
                        graph, _nd["id"], evidence=_ev_partial, reason=step.get("reason"),
                        why=step.get("why"),
                        label=step.get("label"), source="model:update_todos",
                        sources=_srcs)
            except (KeyError, ValueError) as _e:
                errors.append("step %s: %s" % (_nd["id"], _e))
                continue
            changed.append(_nd)
            on_event("graph.node.updated", session=sess["id"], node=_nd,
                     index=graph["nodes"].index(_nd), total=len(graph["nodes"]),
                     changes=["status"])
        # JAG-177: at most ONE step may be 'doing' — demote the extras to 'todo'.
        for _did in taskgraph.enforce_single_doing(graph):
            _dn = taskgraph.find(graph, node_id=_did)
            if _dn:
                on_event("graph.node.updated", session=sess["id"], node=_dn,
                         index=graph["nodes"].index(_dn),
                         total=len(graph["nodes"]), changes=["status"])
        # JAG-268: show the WHOLE current list (like write_todos), not just the
        # changed lines — a lone "- [doing] <label>" read like a stray claim and
        # hid the step in its list context.
        # JAG-269: each line carries the node's ID (id-first addressing) and, for a
        # closed-with-reason step, the reason — so the card shows the whole object.
        # R-4: a step closed on the model's WORD (no `sources`/`observed`) is a CLAIM.
        # Naming it HERE, at the moment of the close, is the cheapest place to fix it —
        # measured 2026-12-01 over the live plan store (`plan_claim_share.py`): 51% of
        # `done` steps were claim-only (104/204 across 21 of 42 plans), so the model
        # needs the signal WHILE it is still in the loop, not only at the closing
        # read-back. Response text only — no extra round, no model call.
        _cl = set(taskgraph.claim_only_nodes(graph))

        def _render_line(_n):
            _extra = ("  (%s: %s)" % (_n.get("status"), _n.get("reason"))
                      if _n.get("reason") else "")
            _claim = ("  (CLAIM: no source — add `sources` or reopen)"
                      if _n.get("status") == "done" and _n.get("id") in _cl else "")
            return "- [%s] %s %s%s%s" % (_n.get("status", "open"), _n.get("id", ""),
                                         _n.get("label", ""), _extra, _claim)
        _out = ("\n".join(_render_line(n)
                          for n in taskgraph.plan_nodes(graph))[:2000]
                or "no step changed")
        if errors:
            _out = (_out + "\n! " + "\n! ".join(str(e) for e in errors))[:2000]
        _err = "; ".join(str(e) for e in errors)[:400]
        _n_steps = len([s for s in steps if isinstance(s, dict)])
        on_event("tool.result", session=sess["id"], tool="todo.update", ok=(not errors),
                 exit_code=(0 if not errors else 1), backend="harness", args={"steps": steps},
                 output=_out, stderr=(_err or None),
                 summary="task list: %d/%d step(s) updated%s"
                         % (len(changed), _n_steps,
                            (", %d rejected" % len(errors)) if errors else ""))
        # JAG-190: persist so the card survives a reload.
        persist_tool_card(sess, "todo.update", (not errors), args={"steps": steps},
                          result=_out, error=_err, exit_code=(0 if not errors else 1),
                          backend="harness", node=node, after=after,
                          say=(say or None))
        # JAG-449: return the REFUSAL reasons too, so the caller can put them in
        # the model-facing nudge (they were previously only in the tool card).
        return len(changed), errors
    except Exception as e:  # noqa: BLE001 — the task list must never break chat
        try:
            on_event("tool.result", session=sess["id"], tool="todo.update",
                     ok=False, backend="harness", stderr=str(e)[:200])
            persist_tool_card(sess, "todo.update", False, error=str(e)[:200],
                              backend="harness", node=node, after=after,
                              say=(say or None))
        except Exception:  # noqa: BLE001
            pass
        return 0, [str(e)[:200]]


def _apply_chat_replan(sess, act, on_event, node=None, after=None, say=None):
    """Harness action `replan_todos`: a brief, controlled re-plan (JAG-75).

    The model asks for the graph to be extended/corrected; only NEW steps are
    generated, existing nodes are preserved, and the loop then resumes the plan.
    """
    try:
        graph = taskgraph.ensure(sess["id"], session_id=sess["id"])
        on_event("tool.call", session=sess["id"], tool="todo.replan", args={}, inline=True,
                 say=(say or None))
        added = taskgraph.replan_from_model(
            graph, act.get("note") or act.get("goal") or "", on_event=on_event) or []
        on_event("tool.result", session=sess["id"], tool="todo.replan", ok=True,
                 exit_code=0, backend="harness",
                 summary="re-plan: +%d step(s)" % len(added))
        # JAG-190: persist so the card survives a reload.
        persist_tool_card(sess, "todo.replan", True,
                          result="re-plan: +%d step(s)" % len(added),
                          exit_code=0, backend="harness", node=node, after=after,
                          say=(say or None))
        return len(added)
    except Exception as e:  # noqa: BLE001 — the task list must never break chat
        try:
            on_event("tool.result", session=sess["id"], tool="todo.replan",
                     ok=False, backend="harness", stderr=str(e)[:200])
            persist_tool_card(sess, "todo.replan", False, error=str(e)[:200],
                              backend="harness", node=node, after=after,
                              say=(say or None))
        except Exception:  # noqa: BLE001
            pass
        return 0


def _exc_text(exc, limit=300):
    """An exception's text with URLs and token-shaped strings scrubbed.

    A lane/model error reaches OTHER sessions through `sessions.peek` /
    `sessions.lifecycle` and the run ledger, so a provider URL or a query-string
    credential must not travel in it.
    """
    import re as _re
    t = str(exc or "")
    t = _re.sub(r"[a-zA-Z][a-zA-Z0-9+.-]*://\S+", "<url>", t)
    t = _re.sub(r"(?i)\b(bearer|api[_-]?key|token|secret)\s*[=:]\s*\S+",
                r"\1=<redacted>", t)
    return t[:limit]


def _lane_failure(sess, on_event, lane, exc):
    """J16.1 (B): a RAISED lane failure is SURFACED with its control cause.

    The chat loop's lanes (todo.write, todo.update, subagent, goal, batch) must
    never let an exception escape and end the run: the failure becomes a typed
    event (the lane, the exception type, the reason) and an observation the model
    can act on, and the turn keeps going.
    """
    msg = ("%s failed: %s: %s" % (lane, type(exc).__name__, _exc_text(exc)))
    try:
        sid = (sess or {}).get("id")
        publish("lane.error", session=sid, lane=lane, error=msg)
        on_event("tool.result", session=sid, tool=lane, ok=False,
                 exit_code=1, backend="harness", error=_exc_text(exc),
                 summary=lane + ": error", inline=True)
    except Exception:  # noqa: BLE001 — reporting a failure must never raise
        pass
    return msg


def _apply_chat_subagent(sess, act, on_event, node=None, after=None, state=None, say=None):
    """Harness action `subagent` (JAG-189): delegate ONE subtask to a child run.

    The chat loop spawns a subagent (isolated transcript, its own task list, the
    same tools/approvals/sandbox), WAITS for it, and feeds its summary back as
    the next observation. Mirrors the HTTP `/api/subagent/spawn` endpoint and the
    MCP `longrun_subagent` tool, so the model can actually delegate: before
    JAG-189 the action existed but was nowhere in the model's menu, so a request
    to "delegate to a subagent" looped forever.
    """
    try:
        from longrun.agent import subagent as _sub
        _act = act if isinstance(act, dict) else {}
        _args = _act.get("args") if isinstance(_act.get("args"), dict) else {}
        # 2026-11-28: the delegated brief is an AIM (`aim`); `goal` stays accepted.
        goal = str(_act.get("aim") or _args.get("aim") or _act.get("goal")
                   or _args.get("goal") or _act.get("detail") or "").strip()
        if not goal:
            on_event("tool.result", session=sess["id"], tool="subagent", ok=False,
                     backend="harness", exit_code=1, summary="subagent: aim required")
            persist_tool_card(sess, "subagent", False, error="aim required",
                              backend="harness", node=node, after=after,
                              say=(say or None))
            return "subagent error: aim required"
        try:
            max_steps = int(_act.get("max_steps", _args.get("max_steps",
                                                        _sub.default_steps())))
        except (TypeError, ValueError):
            max_steps = _sub.default_steps()
        model = _act.get("model") or _args.get("model") or None
        # JAG-451: an optional named role brief (config/subagents.yaml).
        role = str(_act.get("role") or _args.get("role") or "").strip() or None
        # Worktree duty (subagent.spawn fail-closed): a coder/editor child
        # needs its worktree hint, else the spawn refuses loudly.
        worktree = str(_act.get("worktree") or _args.get("worktree") or "").strip() or None
        # 2026-12-06: the id exists BEFORE the call event, so the card the operator
        # sees already names the child whose activity will nest under it; the same
        # `on_event` is handed to `spawn`, which tags every child frame with this id
        # and the parent session/turn — the live transcript can then paint the child.
        # Operator (2026-12-17): passing `subagent_id` (alias `recall`) RECALLS an
        # existing child — same id, same thread — instead of starting a fresh one;
        # the child stays recallable until its session is reset or deleted.
        recall = str(_act.get("subagent_id") or _args.get("subagent_id")
                     or _act.get("recall") or _args.get("recall") or "").strip()
        # 2026-12-30: the ONE documented opt-in — this child runs the evidence-
        # backed GOAL LOOP over the aim as its OBJECTIVE (plan/goal.py, keyed on
        # the child's own run id). Absent: a plain brief, unchanged. STRICT parse
        # (one helper, both paths): the string "false"/"0" must NOT enable it.
        # 2026-12-31 (autodebug 20261231-1212): TRI-STATE — None means the caller
        # said nothing about goal_mode, so a RESUME inherits the child record's
        # flag (a parked goal_mode child used to be resumed as a plain brief
        # because this path passed an explicit False).
        _gm_raw = _act.get("goal_mode")
        _gm_given = "goal_mode" in _act
        if _gm_raw is None and isinstance(_args, dict) and "goal_mode" in _args:
            _gm_raw, _gm_given = _args.get("goal_mode"), True
        goal_mode = _sub.goal_mode_flag(_gm_raw)
        goal_mode_arg = goal_mode if _gm_given else None
        sid = recall or _sub.new_id()
        if recall:
            # A resume with no explicit flag inherits the child's own goal_mode
            # (the record carries it) — never a silent downgrade to a plain brief.
            goal_mode = (goal_mode_arg if goal_mode_arg is not None else
                         _sub.goal_mode_flag((_sub.load_record(sid) or {})
                                             .get("goal_mode")
                                             or (_sub.load_record(sid) or {})
                                             .get("goal_mode_requested")))
        on_event("tool.call", session=sess["id"], tool="subagent",
                 args={"aim": goal, "max_steps": max_steps, "model": model,
                       "role": role, "subagent_id": sid, "recalled": bool(recall),
                       "goal_mode": goal_mode},
                 inline=True, say=(say or None))
        if recall:
            spawned = _sub.resume(recall, goal, parent_run_id=sess["id"],
                                  max_steps=max_steps, model=model,
                                  depth=_sub.depth_of(sess["id"]) + 1,
                                  role=role, session=sess["id"],
                                  on_event=on_event, worktree=worktree,
                                  goal_mode=goal_mode_arg) or {}
        else:
            spawned = _sub.spawn(goal, parent_run_id=sess["id"], max_steps=max_steps,
                                 model=model, depth=_sub.depth_of(sess["id"]) + 1,
                                 role=role, session=sess["id"], subagent_id=sid,
                                 on_event=on_event, worktree=worktree,
                                 goal_mode=goal_mode) or {}
        if not spawned.get("subagent_id"):
            err = spawned.get("error") or "spawn failed"
            on_event("tool.result", session=sess["id"], tool="subagent", ok=False,
                     backend="harness", exit_code=1,
                     args={"aim": goal, "max_steps": max_steps, "subagent_id": sid,
                           "role": role},
                     # The refused-spawn frame carries the reason on `error`, the
                     # SAME field the persisted card and the running path use: the
                     # chip read `data.error` and the body rendered `data.output` —
                     # neither existed here, so a refusal showed as a bare
                     # 'subagent: ...' summary and a blank body.
                     error=str(err)[:300],
                     summary="subagent: " + str(err))
            persist_tool_card(sess, "subagent", False, error=str(err),
                              args={"aim": goal, "max_steps": max_steps,
                                    "subagent_id": sid, "role": role},
                              backend="harness", node=node, after=after,
                              say=(say or None))
            return "subagent error: %s" % err
        sid = spawned["subagent_id"]
        res = _sub.collect(sid, timeout=SUBAGENT_WAIT,
                           parent_session_id=sess["id"]) or {}
        if res.get("steer_pending"):
            # b37ecbf39d16: a steer arrived while the child runs. Return at
            # once so the loop boundary can apply it; the child keeps running
            # and stays collectable — this is NOT a failed delegation, so the
            # delegated node is left untouched and the card carries no error.
            on_event("tool.result", session=sess["id"], tool="subagent", ok=True,
                     exit_code=0, backend="subagent",
                     args={"aim": goal, "max_steps": max_steps, "subagent_id": sid,
                           "run_id": spawned.get("run_id"), "role": role,
                           "recalled": bool(recall)},
                     output="steer pending — child still running",
                     summary="subagent %s: steer pending, still running" % sid)
            persist_tool_card(sess, "subagent", True,
                              args={"aim": goal, "max_steps": max_steps,
                                    "subagent_id": sid,
                                    "run_id": spawned.get("run_id"),
                                    "role": role, "recalled": bool(recall)},
                              result="steer pending — child still running",
                              exit_code=0, backend="subagent", node=node,
                              after=after, say=(say or None))
            return ("Subagent %s is still running — a steer arrived, so this "
                    "wait returned early (the child was NOT stopped and is NOT "
                    "failed). Act on the steer now. To collect the child later, "
                    "once it has finished, re-enter with "
                    '{"action":"subagent","subagent_id":"%s","aim":"<next step>"}'
                    " — do not re-enter while it is still running, that starts "
                    "a second run under the same id." % (sid, sid))
        summary = str(res.get("summary") or "").strip()
        ok = bool(res.get("ok"))
        # JAG-320: remember the OUTCOME on the delegated step's node (durable, so a
        # later `update_todos ... done` cannot close a step whose subagent failed —
        # even hours later or after a restart). A successful delegation clears it.
        if node:
            try:
                _g = taskgraph.load(sess["id"])
                if _g:
                    taskgraph.record_delegation(_g, node, ok,
                                                error=res.get("error"), subagent_id=sid)
            except Exception:  # noqa: BLE001
                pass
        from longrun.memory.stores import bounded_json
        out = summary or bounded_json(res, 1500)
        if ok:
            # The caller only ever receives this length-capped digest. Record the
            # child's durable record so the close-out read-back can name the SOURCE.
            _record_delegated(state, "subagent", goal, sid, out[:4000])
        rid = spawned.get("run_id")
        steps_n = int(res.get("steps") or 0)
        on_event("tool.result", session=sess["id"], tool="subagent", ok=ok,
                 exit_code=0 if ok else 1, backend="subagent",
                 args={"aim": goal, "max_steps": max_steps, "subagent_id": sid, "run_id": rid,
                       "steps": steps_n, "role": role, "recalled": bool(recall)},
                 output=out[:4000],
                 # The card must name WHY it failed: `collect()` already computed a
                 # real reason (`subagent truncated: termination=max_steps`,
                 # `subagent reported NOT DONE: ...`). Dropping it left the UI
                 # painting the bare word 'failed' next to a green-less card.
                 error=(str(res.get("error") or "")[:300] or None),
                 summary="subagent %s: %s" % (sid, "done" if ok else "error"))
        # JAG-190: persist so the card survives a reload. `run_id` lets the WebUI
        # fetch the child's trace after a refresh and show its activity again.
        persist_tool_card(sess, "subagent", ok,
                          args={"aim": goal, "max_steps": max_steps,
                                "subagent_id": sid, "run_id": rid,
                                "steps": steps_n, "role": role,
                                "recalled": bool(recall)},
                          result=out[:4000], exit_code=0 if ok else 1,
                          # The SAME verdict as the live frame: a reload rebuilds the
                          # card from this record, and without it the refreshed card
                          # fell back to the bare word 'failed' the operator complained
                          # about. Bounded like the emit (a chip, not a traceback).
                          error=(str(res.get("error") or "")[:300] or None),
                          backend="subagent", node=node, after=after,
                          say=(say or None))
        _gv = res.get("goal") if isinstance(res.get("goal"), dict) else None
        _gtxt = ""
        if _gv is not None:
            # 2026-12-31 (review): `missing` may not be a list — joining a str
            # would emit it character by character.
            _gmiss = _gv.get("missing")
            _gmiss = ([str(m) for m in _gmiss[:6]] if isinstance(_gmiss, list)
                      else ([str(_gmiss)] if _gmiss else []))
            _gtxt = ("\nGoal verdict: %s%s"
                     % ("VERIFIED" if _gv.get("verified") else "INCOMPLETE (not verified)",
                        (" — %s" % "; ".join(_gmiss)[:300]) if _gmiss else ""))
        if ok:
            # The digest is capped; the durable child record is the full deliverable.
            # 2026-12-08 (operator: "non vedo nessun hyperlink del job J133"): the path
            # is CODE, which _linkJobs deliberately leaves copyable — a subagent has NO
            # job id to link, so the record line stays as-is and says where to read.
            # Operator (2026-12-17): tell the caller the child is RECALLABLE — the
            # id is reusable for follow-ups that keep its thread.
            return ("Subagent %s finished (goal: %s).\nFull record: %s\n"
                    "Recall it for a follow-up that keeps its context: "
                    '{"action":"subagent","subagent_id":"%s","aim":"<next step>"}\n'
                    "Result (digest):\n%s"
                    % (sid, goal[:120], _sub.rec_path(sid), sid, out[:4000])
                    + _gtxt)
        # JAG-320: say FAILED plainly (the old text said "finished" even on
        # failure) and forbid closing the delegated step on the back of it.
        _ls = res.get("last_state") if isinstance(res.get("last_state"), dict) else {}
        _le = str(res.get("last_error") or _ls.get("last_observation") or _ls.get("last_note") or "")
        _ls_txt = (" Last state: %s" % _le[:300]) if _le else ""
        if _ls.get("last_action"):
            _ls_txt += " Last action: %r" % (_ls.get("last_action"),)
        return ("Subagent %s FAILED: %s. Full record: %s.%s This delegated step is NOT done — retry "
                "the delegation (recall the same child with "
                '{"action":"subagent","subagent_id":"%s","aim":"<next step>"}), do '
                "the work yourself, or mark the step blocked."
                % (sid, str(res.get("error") or "unknown")[:200], _sub.rec_path(sid), _ls_txt, sid))
    except Exception as e:  # noqa: BLE001 — delegation must never break chat
        try:
            on_event("tool.result", session=sess["id"], tool="subagent", ok=False,
                     backend="harness", exit_code=1, stderr=str(e)[:200],
                     summary="subagent: error")
            persist_tool_card(sess, "subagent", False, error=str(e)[:200],
                              backend="harness", node=node, after=after,
                              say=(say or None))
        except Exception:  # noqa: BLE001
            pass
        return "subagent error: %s" % e


def _direct_reports_hint(me):
    """' — your direct reports are A22, A23; dispatch through them' (or '').

    The delegation rule (`architect.can_delegate`) reaches ONLY an agent's DIRECT
    reports, but `agent.list {of:X}` shows the whole SUBTREE, so an agent picks a
    grandchild by mistake. Naming the real reports turns a refusal into the fix
    (measured 2026-12-04: a dispatch to a grandchild was refused and cost a
    retry). Never raises — a hint must never break a dispatch.
    """
    try:
        from longrun.agent import agents as _agents_mod
        mid = str((me or {}).get("id") or "")
        mine = [str(i) for i in _agents_mod.REGISTRY.team_of(mid) if str(i) != mid]
    except Exception:  # noqa: BLE001 — a hint must never break a dispatch
        return ""
    return (" — your direct reports are %s; dispatch through them"
            % ", ".join(mine)) if mine else ""


def _apply_chat_dispatch(sess, act, on_event, node=None, after=None, state=None):
    """RETIRED (evo/retire-dispatch): `dispatch` is entirely contained in
    `agentcall.launch`. This stub never runs — routing refuses the action
    before it gets here. Kept so stray imports fail loudly, not silently."""
    try:
        on_event("tool.result", session=sess["id"], tool="dispatch", ok=False,
                 backend="harness", exit_code=1, summary="dispatch: retired")
    except Exception:  # noqa: BLE001 — the retired stub's return is the outcome; the event is best-effort
        pass
    return ("dispatch is retired: use the `agentcall` tool "
            "(`agentcall.launch {\"agents\":[\"<A-id>\"],\"aim\":\"<subtask>\"}`)")

def _dispatch_detached(sess, me, member, aim, on_event, node=None, after=None):
    """RETIRED (evo/retire-dispatch): detached dispatch lives in `agentcall.launch`."""
    return ("dispatch is retired: use the `agentcall` tool "
            "(`agentcall.launch {\"agents\":[\"<A-id>\"],\"aim\":\"<subtask>\"}`)")

def _apply_chat_goal_action(sess, act, on_event, node=None, after=None, state=None,
                            say=None):
    """Harness action `goal` (operator 2026-11-28): a LEAD hands a DIRECT REPORT the
    SAME durable goal the `/goal` slash command creates — ONE backend
    (`plan/goal.py` + `httpapi.start_goal_turn`), never a second mechanism — and can
    READ or EDIT the report's live steps.

    Operator (Telegram session, 2026-11-27): *"un capo puo dare il comando slash goal
    all'agente sotto e modificarglielo anche live ... leggendo il suo step intermedi
    ... proprio con stesso backend corrente del goal"*.

    The distinction this action exists for: the JOB/ROUTINE `goal` field is a plain
    delegation BRIEF (an AIM) handed as text, with no lifecycle; THIS sets the durable,
    independently-verified GOAL on the other session (statuses active/paused/completed,
    steps read from the plan graph, a verdict the harness recomputes). Same word,
    two names — `aim` for the brief, `goal` for the durable objective.

    `op`: get | set | edit | pause | resume | delete. Scope mirrors delegation:
    only one of your DIRECT reports may be addressed.
    """
    try:
        from longrun.agent import agents as agents_mod
        from longrun.plan import goal as goal_mod

        _act = act if isinstance(act, dict) else {}
        _args = _act.get("args") if isinstance(_act.get("args"), dict) else {}

        def _pick(*keys):
            for k in keys:
                v = _act.get(k)
                if v in (None, "") and k in _args:
                    v = _args.get(k)
                if v not in (None, ""):
                    return v
            return None

        to = str(_pick("agent", "to") or "").strip()
        op = str(_pick("op", "verb", "cmd") or "get").strip().lower()
        objective = str(_pick("objective", "goal", "detail") or "").strip()

        def _fail(msg):
            on_event("tool.result", session=sess["id"], tool="goal", ok=False,
                     backend="harness", exit_code=1, summary="goal: " + msg)
            persist_tool_card(sess, "goal", False, error=msg, backend="harness",
                              node=node, after=after, say=(say or None))
            return "goal error: %s" % msg

        if not to:
            return _fail('agent required (a direct report A-id, or a subagent id you spawned)')
        # 2026-12-30: a child THIS session spawned is addressed by its subagent
        # id, under the SAME ownership rule as delegation: own children only,
        # never another session's. Its durable goal is keyed on the child's OWN
        # run id (plan/goal.py) — the one store, the one verifier.
        me = agents_mod.REGISTRY.get(sess["id"]) or {}
        is_child = False
        member = {}
        sid2 = None
        try:
            from longrun.agent import subagent as _sub_mod
            _child = _sub_mod.load_record(to) if str(to).startswith("sub_") else None
        except Exception:  # noqa: BLE001 — a lookup hiccup refuses, never raises
            _child = None
        if _child:
            # OWNERSHIP (security): the recorded SPAWNER only — the `parent`
            # field. `session` is BILLING metadata (who pays for the child's
            # model calls), never ownership: authorising on it would let any
            # session named for billing read/set/delete the child's goal.
            # Pinned by 7c41d9e0a2b6 C2/C2c.
            _owner = {str(_child.get("parent") or "")} - {""}
            if str(sess["id"]) not in _owner:
                return _fail("subagent %r is not a child of this session" % to)
            is_child = True
            sid2 = str(_child.get("run_id") or "")
            if not sid2:
                return _fail("subagent %s has no run id yet" % to)
            member = {"id": _child.get("id"),
                      "name": "subagent child of this session", "session": None}
        if not is_child:
            if not me.get("id"):
                return _fail("this session is not an org agent — designate it first")
            from longrun.agent import architect as _arch_gate
            _ok, member = _arch_gate.can_delegate(sess["id"], to)
            if not _ok:
                return _fail("%r is not one of your direct reports%s"
                             % (to, _direct_reports_hint(me)))
            sid2 = member.get("session")
            if not sid2:
                return _fail("teammate %s has no session" % member.get("id"))

        # A subagent child is addressed by its RUN id: say so instead of calling it
        # a session (it has none — the run is the goal key).
        _where = (("child run %s" % sid2) if is_child else ("session %s" % sid2))
        on_event("tool.call", session=sess["id"], tool="goal",
                 args={"agent": member.get("id"), "op": op,
                       "objective": objective[:200], "session": sid2}, inline=True,
                 say=(say or None))
        model2 = _pick("model") or member.get("model") or None

        def _pursue():
            """Start the SAME detached pursuit turn `/goal resume` starts.

            A subagent child has no session to start a chat turn on — its goal is
            pursued by the child's own run, so there is nothing to launch here.
            """
            if is_child:
                return None
            try:
                from longrun.core import httpapi as _httpapi
                return _httpapi.start_goal_turn(sid2, model2)
            except Exception:  # noqa: BLE001 — the goal is set even if no turn starts
                return None

        if op in ("get", "read", "status", "show"):
            st = goal_mod.status(sid2) or {}
            rec = st.get("goal") or {}
            pr = st.get("progress") or {}
            if not rec:
                out = ('%s (%s) has NO durable goal on %s. Set one with '
                       'op:"set" and an `objective`.'
                       % (member.get("id"), member.get("name") or "", _where))
            else:
                _miss = (st.get("verification") or {}).get("missing") or []
                out = ("%s (%s) goal [%s]\n"
                       "- objective: %s\n"
                       "- status: %s\n"
                       "- steps: %d/%d done, %d open, %d struck, %d unproven\n"
                       "- verified: %s%s"
                       % (member.get("id"), member.get("name") or "", _where,
                          rec.get("objective") or "(none)",
                          st.get("effective_status") or "",
                          int(pr.get("done") or 0), int(pr.get("steps") or 0),
                          int(pr.get("open") or 0), int(pr.get("struck") or 0),
                          int(pr.get("unproven") or 0),
                          "yes" if pr.get("complete") else "no",
                          (" — could NOT confirm: " + "; ".join(
                              str(m) for m in _miss[:3])) if _miss else ""))
        elif op in ("set", "assign", "start"):
            if not objective:
                return _fail('op "set" needs an `objective` (what to achieve)')
            ok, reason = goal_mod.can_start(sid2)
            if not ok:
                return _fail(reason)
            rec = goal_mod.start(sid2, objective)
            publish("goal.updated", session=sid2, goal=rec)
            turn = _pursue()
            if is_child:
                _how = ("Set the durable goal on %s (%s) %s — the child's own run "
                        "pursues it under the same verifier.\n- objective: %s\n"
                        % (member.get("id"), member.get("name") or "", _where,
                           objective[:400]))
            else:
                _how = ("Set the durable goal on %s (%s) session %s and started the "
                        "pursuing turn%s.\n- objective: %s\n- the report works until the "
                        "goal is evidence-verified; read/edit/pause it live with this same "
                        'action (op:"get"|"edit"|"pause"|"resume").'
                        % (member.get("id"), member.get("name") or "", sid2,
                           (" (turn %s)" % turn) if turn else " — none started (retry op:\"resume\")",
                           objective[:400]))
            out = _how
        elif op == "edit":
            if not objective:
                return _fail("op \"edit\" needs the new `objective`")
            rec = goal_mod.edit(sid2, objective)
            if rec is None:
                return _fail("no goal exists on %s to edit — use op:\"set\""
                             % member.get("id"))
            publish("goal.updated", session=sid2, goal=rec)
            out = ("Edited the goal on %s (%s): the objective is now %r."
                   % (member.get("id"), member.get("name") or "", objective[:400]))
        elif op in ("pause", "stop"):
            rec = goal_mod.pause(sid2, "paused by %s" % me.get("id"))
            if rec is None:
                return _fail("%s has no ACTIVE goal to pause" % member.get("id"))
            out = ("Paused the goal on %s (%s)."
                   % (member.get("id"), member.get("name") or ""))
        elif op in ("resume", "continue"):
            if is_child:
                # A child has NO turn to re-enter: resuming would flip the record
                # back to `active` with nothing to pursue (an orphaned active goal).
                # Refuse and leave the record exactly as it was.
                return _fail("subagent %s cannot be resumed — its run is over; "
                             "recall it with {\"action\":\"subagent\","
                             "\"subagent_id\":\"%s\",\"aim\":\"<next step>\"}"
                             % (member.get("id"), member.get("id")))
            rec = goal_mod.resume(sid2)
            if rec is None:
                return _fail("%s has no PAUSED goal to resume" % member.get("id"))
            turn = _pursue()
            out = ("Resumed the goal on %s (%s) and started the pursuing turn%s."
                   % (member.get("id"), member.get("name") or "",
                      (" (turn %s)" % turn) if turn else " — none started"))
        elif op in ("delete", "remove", "clear"):
            if not goal_mod.delete(sid2):
                return _fail("%s has no goal to delete" % member.get("id"))
            out = ("Deleted the goal on %s (%s) — no record left."
                   % (member.get("id"), member.get("name") or ""))
        else:
            return _fail("unknown op %r (use get|set|edit|pause|resume|delete)" % op)

        on_event("tool.result", session=sess["id"], tool="goal", ok=True,
                 exit_code=0, backend="harness",
                 args={"agent": member.get("id"), "op": op, "session": sid2},
                 output=out, summary="goal %s %s" % (op, member.get("id")))
        persist_tool_card(sess, "goal", True,
                          args={"agent": member.get("id"), "op": op, "session": sid2},
                          result=out, exit_code=0, backend="harness",
                          node=node, after=after, say=(say or None))
        return out
    except Exception as e:  # noqa: BLE001 — a goal operation must never break chat
        try:
            on_event("tool.result", session=sess["id"], tool="goal", ok=False,
                     backend="harness", exit_code=1, stderr=str(e)[:200],
                     summary="goal: error")
            persist_tool_card(sess, "goal", False, error=str(e)[:200],
                              backend="harness", node=node, after=after,
                              say=(say or None))
        except Exception:  # noqa: BLE001
            pass
        return "goal error: %s" % e


# ---------------------------------------------------------------- JAG-533 ----
# Parallel execution of INDEPENDENT calls. Both the tool loop and the subagent
# path used to process exactly ONE call per turn, so N independent reads (or N
# delegated subtasks) cost N turns. The model may now emit
#   {"action":"batch","calls":[<action>, <action>, ...]}
# and the harness runs the items CONCURRENTLY. Two GLOBAL caps bound it, both
# editable from Settings and stored in config/:
#   * runtime.max_parallel_tools (config/tools.yaml)       — tool calls at once
#   * max_parallel               (config/subagents.yaml)   — subagents at once
def _runtime_int(key, default):
    """Read `runtime.<key>` from config/tools.yaml (hot-reload; never raises)."""
    try:
        from longrun.tools import registry
        rt = (registry.load_config() or {}).get("runtime") or {}
        return int(rt.get(key, default))
    except Exception:  # noqa: BLE001 — a bad config must never break a turn
        return default


def parallel_tool_cap():
    """How many tool calls of one `batch` action run at once (always >= 1)."""
    n = _runtime_int("max_parallel_tools", 8)
    return n if n > 0 else 1


def batch_items(act):
    """The full-action dicts carried by a `batch` action (JAG-533)."""
    if not isinstance(act, dict):
        return []
    raw = None
    for k in ("calls", "tool_calls", "batch", "parallel"):
        v = act.get(k)
        if isinstance(v, list):
            raw = v
            break
    return [c for c in (raw or []) if isinstance(c, dict)]


HUMAN_TOOLS = ("human.ask", "human")


def _human_ask_args(act):
    """Args of a `human.ask` call carried by `act`, or None (EV-39).

    The HUMAN IN THE LOOP card is the AGENT's declaration — the harness never
    opens one by itself — so the call has to be recognised BEFORE the tool runs:
    the turn ends WITH the card, and whatever prose the model writes after it is
    never shown. Accepts the bare action, the tool envelope and a batch item,
    because a model spells the same intent in all three.
    """
    if not isinstance(act, dict):
        return None
    items = batch_items(act) if str(act.get("action")) == "batch" else [act]
    for it in items:
        tool = str(it.get("tool") or it.get("action") or "").strip()
        if tool not in HUMAN_TOOLS:
            continue
        args = it.get("args")
        if not isinstance(args, dict):
            args = {k: v for k, v in it.items() if k not in ("action", "tool")}
        return dict(args)
    return None


def _is_human_item(it):
    """True when a batch item IS a `human.ask` call, however it is spelled."""
    if not isinstance(it, dict):
        return False
    return str(it.get("tool") or it.get("action") or "").strip() in HUMAN_TOOLS


def _batch_without_human(act):
    """The same batch action without its `human.ask` items, or None.

    HITL-BATCH (2026-11-05): the card was opened BEFORE the batch ran, so every
    sibling call in the same batch was silently dropped — measured on session
    `architect` msg 138 (`python.run` + `http.fetch` + `web.search` +
    `human.ask {"question":"placeholder"}`: three calls never executed). The
    independent calls now run first and the card comes after them; the work is
    never paid for and thrown away.
    """
    if not isinstance(act, dict):
        return None
    if str(act.get("action") or "").strip().lower() != "batch":
        return None
    for key in ("calls", "tool_calls", "batch", "parallel"):
        items = act.get(key)
        if not isinstance(items, list):
            continue
        rest = [it for it in items if not _is_human_item(it)]
        if len(rest) == len(items) or not rest:
            return None
        out = dict(act)
        out[key] = rest
        return out
    return None


def _is_dispatch_item(it):
    """RETIRED (evo/retire-dispatch): the harness has no dispatch lane.

    Kept ONLY as the retired-message detector, so every spelling the model used
    to reach a teammate — exact action, tool envelope, or a bare
    `{agent/to + aim/goal/detail}` — is answered with "use agentcall" instead of
    silently dropping (batch lane) or, worse, becoming a Session-Job subagent
    with a different target. No delegation ever runs here; `subagent` and `goal`
    actions are never dispatch."""
    if not isinstance(it, dict):
        return False
    action = str(it.get("action") or "").strip().lower()
    tool = str(it.get("tool") or it.get("name") or "").strip().lower()
    if action == "goal" or tool == "goal":
        return False
    if action == "dispatch" or tool == "dispatch":
        return action != "subagent"
    args = it.get("args")
    args = args if isinstance(args, dict) else {}
    has_to = bool(str(it.get("agent") or it.get("to") or args.get("agent")
                        or args.get("to") or "").strip())
    has_aim = bool(str(it.get("aim") or args.get("aim") or it.get("goal")
                        or args.get("goal") or it.get("detail") or "").strip())
    return bool(has_to and has_aim and action not in ("subagent", "goal"))


def _dispatch_key(it):
    """RETIRED (evo/retire-dispatch): no parallel dispatch groups."""
    return None


def _dispatch_wait():
    """RETIRED (evo/retire-dispatch): bounded wait lives in `job.wait` / `agentcall.wait`."""
    return 30


def _split_batch_items(items):
    """Split batch items into (tool_items, subagent_items, dispatch_items).

    RETIRED dispatch lane: dispatch items are still DETECTED (so the caller can
    answer "use agentcall") but never executed as delegations.
    """
    tools, subs, dispatches = [], [], []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        if _is_dispatch_item(it):
            dispatches.append(it)
        elif str(it.get("action") or "") == "subagent" or (
                (it.get("aim") or it.get("goal"))
                and str(it.get("action") or "") != "goal"):
            subs.append(it)
        else:
            tools.append(it)
    return tools, subs, dispatches

# Tools that run INSIDE the one persistent terminal of their caller (term.py).
# They can never overlap: the terminal has a single `busy` slot, so the second
# call returns "busy — wait for the current command" and its work is LOST.
_TERMINAL_TOOLS = frozenset({"shell.exec"})


def _runs_in_shared_terminal(item):
    """True when this batch item must not run concurrently with its siblings.

    `shell` and `shell.exec` are the SAME canonical tool (JAG-535), so the
    canonical name is the only safe comparison.
    """
    try:
        from longrun.tools import registry
        name = registry.canonical_name(str(item.get("tool") or item.get("action") or ""),
                                       item.get("args") or {})
    except Exception:  # noqa: BLE001 — an unknown item simply runs in the pool
        return False
    return name in _TERMINAL_TOOLS


def _is_vision_tool_item(item):
    """True when a batch item calls the vision tool (`agent.VISION_TOOL`).

    A+ (2027-01-01): `image.view` delivers PIXELS by mutating the message the
    single-call lane just appended (`_attach_tool_vision`); a batch observation is
    ONE flat string, so inside a batch the image could never arrive. The tool is
    therefore refused BY NAME in the batch lane and re-issued on its own.
    """
    try:
        from longrun.tools import registry
        name = registry.canonical_name(str(item.get("tool") or item.get("action") or ""),
                                       item.get("args") or {})
    except Exception:  # noqa: BLE001 — an unknown item simply runs in the pool
        return False
    return name == VISION_TOOL


def map_tools(items, cap, fn):
    """Run batch TOOL items with `cap` workers, SERIALISING the terminal ones.

    Results come back in the ORDER of `items` (the model numbered them that way).
    The shell is ONE process per caller, so two `shell` calls in one batch used to
    lose all but the first; the rest of the batch stays parallel.
    """
    from concurrent.futures import ThreadPoolExecutor

    out = [None] * len(items)
    parallel = [(i, it) for i, it in enumerate(items) if not _runs_in_shared_terminal(it)]
    serial = [(i, it) for i, it in enumerate(items) if _runs_in_shared_terminal(it)]
    if parallel:
        with ThreadPoolExecutor(max_workers=max(1, int(cap))) as pool:
            for (i, _it), r in zip(parallel, pool.map(lambda p: fn(p[1]), parallel)):
                out[i] = r
    for i, it in serial:
        out[i] = fn(it)
    return out


# F1 (closeout verification): the tools whose SUCCESS changes the workspace are
# `taskgraph.MUTATING_TOOLS`; a step that ran one may not be closed on a text
# claim when `verifier.closeout` is on — `plan.verify.closeout_gate` asks for it.
_MUTATING_TOOLS = taskgraph.MUTATING_TOOLS


def _note_chat_mutation(sess, tool, args=None, state=None):
    """Mark the current step as `mutated` after a mutating tool succeeded.

    I-7: the file the call touched is recorded beside the tool name, so a job
    whose members ran concurrently can be told which path two of them wrote.

    RG (2026-11-02): it also records the TURN's attribution facts in `state` —
    whether anything at all could have written a file, whether a `shell` ran (its
    target is inside a string, so it is unattributable), and the exact paths the
    file tools named. The read-back uses them so it can no longer report somebody
    else's file as "what YOU WROTE this turn".

    Never raises: bookkeeping for the closeout gate must not break a turn. No
    plan (no current node) means there is nothing to close, so nothing to mark.
    """
    if tool not in _MUTATING_TOOLS:
        return
    if state is not None:
        try:
            state["wrote"] = True
            if str(tool) not in taskgraph.PATH_TOOLS:
                # `shell`/`shell.exec`: the harness must not interpret the command
                # string, so anything in the workspace could be its output.
                state["opaque"] = True
            for p in taskgraph.touched_paths(tool, args):
                ws = chat_workspace(sess) or ""
                full = p if os.path.isabs(p) else os.path.join(ws, p)
                state.setdefault("paths", set()).add(os.path.abspath(full))
        except Exception:  # noqa: BLE001 — attribution is bookkeeping, never a gate
            pass
    try:
        taskgraph.note_mutation_current(taskgraph.load(sess["id"]) or {}, tool,
                                        paths=taskgraph.touched_paths(tool, args))
    except Exception:  # noqa: BLE001
        pass


_READ_TOOLS = ("fs.read", "fs.view", "fs.cat")


def _shell_looks_read_only(command):
    """True when NO segment of `command` can write and at least one only reads.

    The predicate moved to `harness.shellread.looks_read_only` (one owner, next
    to the STRICT `reads_only` the counterfactual gate uses); this alias keeps the
    call site and its truth table unchanged.
    """
    return shellread.looks_read_only(command)


def _note_chat_verification(tool, args, sess, state):
    """Record that the turn re-OPENED an artifact it wrote (`own_verified`).

    The read-back gate exists because a close that never looked at its own output
    is a claim. When the model DID look — `fs.read` of a path this same turn wrote,
    or a read-only shell command after a shell write — that premise is already met;
    asking again bought four extra model round-trips on a one-file task (measured
    2026-11-07, ladder r1: read-back → answer → verify gate → re-read → answer).
    Never raises.
    """
    try:
        if state is None or not state.get("wrote"):
            return
        name = str(tool)
        if name in ("shell.exec", "shell", "terminal"):
            if _shell_looks_read_only((args or {}).get("command")):
                state["own_verified"] = True
            return
        if name not in _READ_TOOLS:
            return
        rel = (args or {}).get("path")
        if not rel:
            return
        ws = chat_workspace(sess) or ""
        full = os.path.abspath(rel if os.path.isabs(rel) else os.path.join(ws, rel))
        if full in (state.get("paths") or set()):
            state["own_verified"] = True
            return
        # A WRITE done through `shell.exec` leaves `paths` empty (`opaque`), so the
        # only attribution available is time: a file this turn modified, opened by
        # fs.read, IS what the turn produced (measured 2026-11-07: ladder r1 used
        # `printf > out/hello.txt` then `fs.read out/hello.txt` and the read-back
        # still fired).
        if state.get("opaque") and os.path.isfile(full):
            since = float(state.get("since") or 0.0)
            if since and os.path.getmtime(full) >= since - 1.0:
                state["own_verified"] = True
    except Exception:  # noqa: BLE001 — bookkeeping for a gate, never a gate itself
        pass


def _claim_step(sess, on_event=None):
    """3822e472b668: the harness itself owns the `doing` claim for the step it works.

    `doing` used to exist only if the MODEL remembered a `todo.update` — measured
    on 2026-11-07 over 20 000 non-delta feed rows: of 45 turn windows that ran
    real tools, **11 published ZERO `doing`** (one ran 509 s / 16 tools, another
    51 tools), so the plan showed a flat grey list while work was happening. The
    harness already decides WHICH step it is working: `_cur_node()` is the node
    every card of the turn is nested under. Promoting THAT node (`todo` ->
    `doing`) when real work starts makes the yellow marker a fact of the turn,
    and `turn_end` (ccc7b4cd2475) demotes it back when the turn ends — the same one
    truth the run state uses.

    Never invents work: a claim the model already made wins (exactly one `doing`),
    a `blocked` step is left alone (it is waiting on something), an empty CURRENT
    plan is not filled from an older one, and no plan means nothing to claim.
    Returns the node id, or None when there is nothing to claim.
    """
    try:
        graph = taskgraph.load(sess["id"])
    except Exception:  # noqa: BLE001 — claiming must never break a call
        return None
    if not graph or not graph.get("nodes"):
        return None
    current = None
    for node in taskgraph.plan_nodes(graph):
        if node.get("status") == "doing":
            return node.get("id")       # the model's own claim wins
        if current is None and node.get("status") == "todo":
            current = node
    if current is None:
        return None
    try:
        node = taskgraph.update_node(graph, current["id"], status="doing",
                                     source="harness:work-start")
    except (KeyError, ValueError):      # noqa: BLE001
        return None
    if on_event:
        try:
            on_event("graph.node.updated", session=sess["id"], node=node,
                     index=graph["nodes"].index(node), total=len(graph["nodes"]),
                     changes=["status"])
        except Exception:  # noqa: BLE001 — a render failure must not stop the work
            pass
    return node.get("id")


def _batch_record_read(repeat_guard, raw_tool, args, sess, obs):
    """Record a successful batch item in the per-path read state (J48.1).

    Mirrors the single-lane post-dispatch update: exact-norm repeats, the
    seen-lines overlap counter, and the reset when a mutating call names a
    tracked path (fs.edit/fs.write or a shell/python edit). Called under
    the guard lock by `_apply_chat_batch`.
    """
    if raw_tool == "fs.read" and isinstance(args, dict) and args.get("path"):
        _rp = _norm_path_key(args.get("path"), sess)
        repeat_guard["read_last_obs"][_rp] = obs
        if repeat_guard["reserved_read"].get(_rp):
            repeat_guard["reserved_read"][_rp] -= 1
        _rn = _obs_identity(obs)
        _prn, _prc = repeat_guard["read_norm_obs"].get(_rp, (None, 0))
        if _prn is not None and _rn != _prn:
            for _h, _p in list(repeat_guard["hash_path"].items()):
                if _p == _rp:
                    repeat_guard["blocked_by_hash"].pop(_h, None)
        repeat_guard["read_norm_obs"][_rp] = (_rn, _prc + 1 if _rn == _prn else 0)
        repeat_guard["read_norm_n"][_rp] = repeat_guard["read_norm_obs"][_rp][1]
        _lines = _read_content_lines(obs)
        _seen = repeat_guard.setdefault("read_seen_lines", {}).setdefault(_rp, set())
        if _read_overlap_frac(_lines, _seen) >= 0.5:
            _ov = repeat_guard.setdefault("read_overlap_n", {})
            _ov[_rp] = _ov.get(_rp, 0) + 1
        else:
            repeat_guard.setdefault("read_overlap_n", {})[_rp] = 0
            repeat_guard.setdefault("blocked_by_path", {}).pop(_rp, None)
        _seen.update(_lines)
    _tracked = (set(repeat_guard.get("read_seen_lines", {}))
                | set(repeat_guard.get("read_norm_n", {})))
    for _wp in _mutated_path_keys(raw_tool, args, sess, _tracked):
        repeat_guard.get("read_seen_lines", {}).pop(_wp, None)
        repeat_guard.get("read_overlap_n", {}).pop(_wp, None)
        repeat_guard.setdefault("blocked_by_path", {}).pop(_wp, None)
        repeat_guard.get("read_norm_obs", {}).pop(_wp, None)
        repeat_guard.get("read_norm_n", {}).pop(_wp, None)
        repeat_guard["chain_prog"].pop("readpath:" + _wp, None)
        repeat_guard["blocked_prog"].pop("readpath:" + _wp, None)


def _apply_chat_batch(sess, act, on_event, av02, node=None, after=None, hist=None,
                      state=None, autonomous=False, say=None, repeat_guard=None):
    """Run the calls of a `batch` action (JAG-533).

    TOOL items share a thread pool sized by `runtime.max_parallel_tools`.
    DISPATCH items are grouped per teammate: different teammates run
    CONCURRENTLY, same-teammate items run sequentially in order (two turns in
    one session must not interleave); they are never spawns and never touch
    the subagent budget.
    SUBAGENT items become ONE Session Job (SJ, JAG-533/SJ): a persisted,
    dependency-ordered graph run by the ready-queue scheduler in
    ``longrun.agent.session_jobs`` — a subjob starts only when its `deps` are
    done and then receives their output as input. One tool.call/tool.result pair
    and one persisted card are emitted per item, in the model's order, and the
    combined observation is fed back as the next step. A batch of fewer than two
    items is NOT handled here — the loop routes it through the single-call path.
    """
    # 2026-12-15 (operator: "il tuo narration non è applicato a regola d'arte,
    # scrive narrative identiche a volte"): the round's narration is ONE prose
    # sentence the model wrote before the whole batch, so it must appear ONCE —
    # on the FIRST card of the round — never copied onto every card. Fanning it
    # out painted the same sentence above all 5 cards of a batch. The first
    # TOOL item (the model's own order) carries it; only when the batch has no
    # tool item does the first Session-Job subagent start carry it. Thread-safe
    # (`_one_tool` runs in a pool, the SJ starts are concurrent).
    import threading as _thr
    _say_lock = _thr.Lock()
    # Bound right after `_split_batch_items` below (tool_items/sub_items do not
    # exist yet at this point).
    _say_first_item = None
    _say_sub_pending = [False]
    # 2026-12-31: the subjob ids whose START frame already carried the narration.
    # The persisted card of a subjob must carry the SAME narration its start frame
    # did — never a sibling's (one narration, one card; see `_say_sub_card`).
    _say_sub_given = {}

    def _say_for(it):
        if _say_first_item is not None and it is _say_first_item and say:
            with _say_lock:
                return say or None
        return None

    def _say_for_sub():
        if say and _say_sub_pending[0]:
            with _say_lock:
                if _say_sub_pending[0]:
                    _say_sub_pending[0] = False
                    return say or None
        return None

    def _say_sub_card(spec):
        """The narration for a subjob's PERSISTED card: exactly the one its start
        frame received, `None` for every sibling. Storing the round's `say` on
        EVERY subjob card painted the same sentence on all of them on reload."""
        return _say_sub_given.get(str((spec or {}).get("id"))) or None

    def _one_tool(it):
        tc = _chat_tool_call(it, av02)
        if not tc:
            _nm = str(it.get("tool") or it.get("action") or "?")
            # A harness action (todo.write/update/replan, subagent, dispatch, finish)
            # is TOP-LEVEL, never a batch item. Saying "not a valid tool call" made the
            # model retry the same item (measured 2026-11-01, GAIA 5d0080cb: four
            # identical `todo.update` items), so name the real rule.
            if _nm in HARNESS_ACTION_NAMES:
                _why = ("%r is a TOP-LEVEL harness action, not a tool: emit it as "
                        '{"action":"%s",...} on its own, outside `calls`' % (_nm, _nm))
            else:
                # BUG-036 (2026-12-14): the top-level refusal for an unknown name
                # appends `_tool_near_misses`' "Did you mean" — or, when the args
                # identify one tool, names THAT (2026-12-08 lesson: args outrank
                # the spelling) — so ONE retry fixes the name. The batch item
                # bounced bare and the model repeated it verbatim. Same suggestion
                # engine, batch phrasing; the original message is unchanged.
                _argv = it.get("args") if isinstance(it.get("args"), dict) else None
                _shape = _tool_by_args_and_name(_nm, _argv) if _argv else ""
                _why = ("batch item is not a valid tool call: %s"
                        % json.dumps(it, ensure_ascii=False, default=str)[:200])
                if _shape:
                    _why += ('\nunknown tool "%s": your args are `%s`\'s inputs: '
                             '{"action":"tool","tool":"%s","args":{…}}.'
                             % (_nm, _shape, _shape))
                else:
                    _near = _tool_near_misses(_nm)
                    if _near:
                        _why += ('\nunknown tool "%s" — Did you mean: %s ? Emit '
                                 '{"action":"tool","tool":"<name>","args":{…}}.'
                                 % (_nm, ", ".join("`%s`" % n for n in _near)))
            return {"tool": _nm, "ok": False, "obs": _why}
        tool, args = tc
        # 2026-12-08: same rule as the single-call lane — an empty call for a tool
        # with REQUIRED arguments is a malformed action, never a failed tool. No
        # tool.call card, no execution; the batch's own observation carries the fix.
        _empty_note = _empty_call_note(tool, args, it)
        if _empty_note:
            on_event("tool.empty_args", session=sess["id"], tool=tool, streak=0,
                     malformed=bool(isinstance(it, dict) and it.get("args_error")))
            return {"tool": tool, "ok": False, "obs": _empty_note}
        _raw_tool = tool
        # Anti-loop (2026-12-25): the batch lane used to bypass the
        # successful-repeat guard entirely (87 rounds, 0 steers). When the
        # caller passes the turn's guard state, a verbatim repeat already at
        # the cap is refused here — not executed — and recorded as blocked.
        _bh = None
        if repeat_guard is not None:
            try:
                _bh = hashlib.sha256(json.dumps(
                    {"t": tool, "a": args}, sort_keys=True,
                    default=str).encode("utf-8")).hexdigest()
            except Exception:  # noqa: BLE001 — a hash failure never blocks work
                _bh = None
            if _bh:
                # Atomic check-and-reserve (iteration 2): the effective count
                # includes reservations by sibling items already in flight, so
                # duplicate items in ONE parallel batch cannot all pass the
                # check before any of them records. The reservation is
                # released when the item records its observation below.
                _is_read = (_raw_tool == "fs.read" and isinstance(args, dict)
                            and bool(args.get("path")))
                _rp = _norm_path_key(args.get("path"), sess) if _is_read else None
                _ro = _raw_tool in (repeat_guard.get("readonly") or ())
                # 2026-12-25 (receipt lane, batch twin of the single lane).
                _rcpt = _raw_tool in (repeat_guard.get("receipt") or ())
                _mint_blocked = None
                _cap_h = 1 if _rcpt else repeat_guard["cap"]
                _cached_obs = None
                with repeat_guard["lock"]:
                    repeat_guard["hash_tool"][_bh] = _raw_tool
                    if _is_mint_tool(_raw_tool, repeat_guard.get("mint") or ()):
                        _mf = repeat_guard.get("mint_failed") or {}
                        _ms = repeat_guard.get("mint_seen") or {}
                        if _bh in _mf:
                            _mint_blocked = (True, _mf[_bh])
                        elif _bh in _ms:
                            _mint_blocked = (False, _ms[_bh])
                    if _bh in (repeat_guard.get("broken") or ()) or ("readpath:" + str(_rp) in (repeat_guard.get("broken") or ()) if _is_read else False):
                        _mint_blocked = (False, repeat_guard["call_obs"].get(_bh) or repeat_guard.get("read_last_obs", {}).get(_rp) or "")
                    _eff = (repeat_guard["same_obs_n"].get(_bh, 0)
                            + repeat_guard["reserved"].get(_bh, 0))
                    if _is_read:
                        _eff = max(_eff, repeat_guard["read_norm_n"].get(_rp, 0)
                                   + repeat_guard["reserved_read"].get(_rp, 0),
                                   repeat_guard.get("read_overlap_n", {}).get(_rp, 0)
                                   + repeat_guard["reserved_read"].get(_rp, 0))
                        repeat_guard["hash_path"][_bh] = _rp
                    _probe = False
                    if _eff >= _cap_h:
                        # 2026-12-25 (progress gate): snapshot the fact set
                        # at the first refusal; a READ-ONLY call earns one
                        # probe re-execution per `probe_progress` DISTINCT
                        # new facts since then (the world may have changed).
                        _snap = repeat_guard["blocked_prog"].get(_bh)
                        if _snap is None:
                            _snap = frozenset(repeat_guard["progress_hashes"])
                            repeat_guard["blocked_prog"][_bh] = _snap
                        if _ro and len(repeat_guard["progress_hashes"] - _snap) >= repeat_guard["probe_progress"]:
                            repeat_guard["blocked_prog"][_bh] = frozenset(
                                repeat_guard["progress_hashes"])
                            _probe = True
                        if _is_read:
                            _rkey = "readpath:" + _rp
                            _rsnap = repeat_guard["blocked_prog"].get(_rkey)
                            if _rsnap is None:
                                repeat_guard["blocked_prog"][_rkey] = frozenset(
                                    repeat_guard["progress_hashes"])
                            elif len(repeat_guard["progress_hashes"] - _rsnap) >= repeat_guard["probe_progress"]:
                                repeat_guard["blocked_prog"][_rkey] = frozenset(
                                    repeat_guard["progress_hashes"])
                                _probe = True
                    _blocked_n_h = 0
                    if _eff >= _cap_h and not _probe:
                        repeat_guard["blocked_by_hash"][_bh] = (
                            repeat_guard["blocked_by_hash"].get(_bh, 0) + 1)
                        _blocked_n_h = repeat_guard["blocked_by_hash"][_bh]
                        # 2026-12-25: snapshot facts at FIRST refusal of
                        # this hash (the read key below already did; the
                        # post-batch gate otherwise snapshots at first
                        # EXCEED, diff always 0, and stops progressing
                        # batch turns — see b58f05b89f3a B1).
                        if _bh not in repeat_guard["chain_prog"]:
                            repeat_guard["chain_prog"][_bh] = frozenset(
                                repeat_guard["progress_hashes"])
                        if _is_read:
                            _bp = repeat_guard.setdefault("blocked_by_path", {})
                            _bp[_rp] = _bp.get(_rp, 0) + 1
                            _rkey = "readpath:" + _rp
                            if _rkey not in repeat_guard["chain_prog"]:
                                repeat_guard["chain_prog"][_rkey] = frozenset(
                                    repeat_guard["progress_hashes"])
                        _blocked_now = True
                        if _ro:
                            _cached_obs = repeat_guard["call_obs"].get(_bh)
                            if _cached_obs is None and _is_read:
                                _cached_obs = repeat_guard["read_last_obs"].get(_rp)
                        elif _rcpt:
                            _cached_obs = repeat_guard["call_obs"].get(_bh)
                    elif _mint_blocked is not None:
                        _blocked_now = True
                    else:
                        repeat_guard["reserved"][_bh] = (
                            repeat_guard["reserved"].get(_bh, 0) + 1)
                        if _is_read:
                            repeat_guard["reserved_read"][_rp] = (
                                repeat_guard["reserved_read"].get(_rp, 0) + 1)
                        _blocked_now = False
                if _blocked_now:
                    if _mint_blocked is not None:
                        return {"tool": tool, "ok": False, "blocked": True,
                                "obs": _repeat_mint_note(tool, _mint_blocked[1],
                                                          failed=_mint_blocked[0])}
                    if _ro:
                        return {"tool": tool, "ok": False, "blocked": True,
                                "obs": _repeat_cached_note(
                                    tool, _eff, _cached_obs, _skill_hints(tool),
                                    blocked_n=_blocked_n_h)}
                    if _rcpt:
                        return {"tool": tool, "ok": False, "blocked": True,
                                "obs": _repeat_receipt_note(
                                    tool, _eff, _cached_obs, _skill_hints(tool),
                                    blocked_n=_blocked_n_h)}
                    return {"tool": tool, "ok": False, "blocked": True,
                            "obs": _repeat_success_block_note(
                                tool, _eff, _skill_hints(tool),
                                blocked_n=_blocked_n_h)}
        tool = _card_tool_name(_raw_tool, args)   # JAG-535: one tool, one name in the card
        # HD-4: capture the call's event id so its result can name it (`caused_by`).
        _call_ev = on_event("tool.call", session=sess["id"], tool=tool,
                            args=_card_args(_raw_tool, args), inline=True,
                            call_id=(it.get("_call_id") if isinstance(it, dict) else None),
                            say=_say_for(it))  # JAG-536: no echo action; say once
        try:
            res = av02.gated_call(tool, args, run_id=sess["id"],
                                  timeout=CHAT_APPROVAL_WAIT,
                                  workspace=chat_workspace(sess),
                                  obs_max=CHAT_OBS_FULL, hist=hist,
                                  trace=_effect_trace(sess),
                                  autonomous=autonomous,
                                  announce=False)   # the tool.result below is this call's one event
        except Exception as e:  # noqa: BLE001
            return {"tool": tool, "ok": False,
                    "obs": "tool %s raised: %s" % (tool, str(e)[:200])}
        status = res.get("status")
        sub = res.get("result") or {}
        ok = status == "executed" and sub.get("ok") is not False
        if ok:
            _note_chat_mutation(sess, tool, args, state=state)   # F1: the step is no longer text-only
            # A batch is the COMMON path for "read the two files I just wrote": without
            # this the read-back could not see that the turn had already opened its
            # own output (measured 2026-11-07, one-task run: two fs.read inside a batch,
            # read-back + verify gate still fired).
            _note_chat_verification(tool, args, sess, state)
        obs = res.get("observation") or res.get("error") or str(status)
        # JAG-88 parity: the single-call path renders up to CHAT_OBS_FULL and then
        # offloads; a batch used to cut EVERY observation at 4000 chars with no
        # marker, so a 5 KB reference file reached the model missing its last rows
        # and was read as complete. `_fit_batch_observations` now owns the budget.
        obs = str(obs)[:CHAT_OBS_FULL]
        on_event("tool.result", session=sess["id"], tool=tool, ok=ok, args=args,
                 output=obs, data=sub.get("data"),
                 # HD-4: name the `tool.call` this result derives from.
                 caused_by=(_call_ev or {}).get("id"),
                 # Round 89 (A54 r88 O1): the gate's approval id is the ONLY link
                 # from this result to the decision that authorised it — the
                 # duplicate event that used to carry it is gone (round 88).
                 approval=(res.get("approval") or {}).get("id"),
                 summary="%s: %s" % (tool, "ok" if ok else (status or "error")))
        try:
            persist_tool_card(sess, tool, ok, args=args, result=obs,
                              exit_code=0 if ok else 1, node=node, after=after,
                              data=sub.get("data"), say=_say_for(it))
        except Exception:  # noqa: BLE001
            pass
        if repeat_guard is not None and ok and _bh:
            with repeat_guard["lock"]:
                if repeat_guard["reserved"].get(_bh):
                    repeat_guard["reserved"][_bh] -= 1
                _prev_o = repeat_guard["call_obs"].get(_bh)
                _same_o = (_prev_o is not None
                           and _obs_identity(_prev_o) == _obs_identity(obs))
                repeat_guard["call_obs"][_bh] = obs
                repeat_guard["same_obs_n"][_bh] = (
                    repeat_guard["same_obs_n"].get(_bh, 0) + 1) if _same_o else 0
                if not _same_o:
                    # Progress is PER CALL HASH (iteration 2): a progressing
                    # sibling must not reset another call's blocked chain.
                    repeat_guard["blocked_by_hash"].pop(_bh, None)
                    # 2026-12-25 (progress gate): record the new fact for the
                    # turn-level stop/probe accounting (see the single lane).
                    repeat_guard["progress_hashes"].add(_bh)
                    repeat_guard["chain_prog"].pop(_bh, None)
                    repeat_guard["blocked_prog"].pop(_bh, None)
                _batch_record_read(repeat_guard, _raw_tool, args, sess, obs)
        if repeat_guard is not None and _bh and _is_mint_tool(_raw_tool, repeat_guard.get("mint") or ()):
            with repeat_guard["lock"]:
                if ok:
                    repeat_guard.setdefault("mint_seen", {})[_bh] = obs
                elif status == "executed":
                    repeat_guard.setdefault("mint_failed", {})[_bh] = obs
        return {"tool": tool, "ok": ok, "obs": obs}

    # 20270101-0403 janitor (autodebug 20261231-2029): validate EVERY item BEFORE
    # running any of them. A top-level harness action inside `calls` used to be
    # dropped silently while its tool siblings ran, leaving the todo step
    # [doing] with no error in the result envelope. Refuse the WHOLE batch,
    # naming the item index and the correct shape; nothing runs.
    _raw_items = batch_items(act)
    for _idx, _it in enumerate(_raw_items):
        if not isinstance(_it, dict):
            return ("Batch REFUSED: item %d is not an object (%s) — nothing ran. "
                    "Each call must be {\"action\":\"tool\",\"tool\":\"<name>\",\"args\":{...}}."
                    % (_idx, type(_it).__name__))
        _nm = str(_it.get("tool") or _it.get("action") or "").strip()
        if (_nm in HARNESS_ACTION_NAMES and _nm != "subagent"
                and not _chat_tool_call(_it, av02)):
            return ("Batch REFUSED: item %d (%r) is a TOP-LEVEL harness action, "
                    "not a batch item — nothing ran. Emit it on its own as "
                    '{"action":"%s",...} outside `calls`, then re-issue the batch '
                    "without it." % (_idx, _nm, _nm))
    tool_items, sub_items, dispatch_items = _split_batch_items(_raw_items)
    # A+ (2027-01-01): the vision tool's image can only arrive through the
    # single-call lane, so it is refused here BY NAME instead of silently
    # running with nothing delivered (the corrected call costs one round).
    _solo_vision = [it for it in tool_items if _is_vision_tool_item(it)]
    if _solo_vision:
        tool_items = [it for it in tool_items if not _is_vision_tool_item(it)]
    # 2026-12-15: the round's narration goes on the FIRST card — the first TOOL
    # item (the model's own order), else the first Session-Job subagent start.
    _say_first_item = tool_items[0] if tool_items else None
    _say_sub_pending = [bool(say) and not tool_items]
    if tool_items:
        # 3822e472b668: a batch of real tool calls IS work — the step it runs for is `doing`
        # even when the model did not say so, so the plan never shows a flat list
        # while the turn is executing (one claim, not one per parallel item).
        _claim_step(sess, on_event)
    results = []
    for _it in _solo_vision:
        results.append({"tool": VISION_TOOL, "ok": False, "blocked": True,
                        "obs": ("`%s` cannot run inside a batch: its image reaches the "
                                "turn as PIXELS through the single-call lane, while a "
                                "batch observation is plain text. Call it on its own."
                                % VISION_TOOL)})
    if tool_items:
        results.extend(map_tools(tool_items, parallel_tool_cap(), _one_tool))
    if sub_items:
        # JAG-533/SJ: the subagent items of a batch become ONE Session Job (SJ) —
        # a persisted, dependency-ordered graph. A subjob STARTS only when the
        # subjobs it names in `deps` finished, and then receives their output
        # (`## Input from dependencies`). Items with no deps still start together
        # under the parallel-subagent cap: same wall clock as the naive waves,
        # now durable and introspectable.
        from longrun.agent import session_jobs as _sj
        created = _sj.create(sess["id"],
                             str(act.get("aim") or act.get("goal")
                                 or act.get("thought") or "batch"),
                             sub_items)
        if not created.get("ok"):
            for it in sub_items:
                results.append({"tool": "subagent", "ok": False,
                                "obs": "batched subagent refused: %s"
                                       % created.get("error")})
        else:
            def _sj_hook(kind, spec):
                # JAG-660: a BATCHED subagent is a Session-Job subjob, and its card used
                # to carry only {sj,label,deps} — the operator could not read the AIM he
                # handed the child, nor the role/model, while the single (non-batch)
                # path has always carried it. The brief is the input of a delegation:
                # name it in the call AND in the persisted card, exactly like
                # `_apply_chat_subagent` does.
                _brief = {"aim": str(spec.get("aim") or ""),
                          "role": spec.get("role") or None,
                          "model": spec.get("model") or None,
                          "max_steps": spec.get("max_steps"),
                          # 2026-12-31 (autodebug 20261231-1118): the durable-goal
                          # opt-in rides the card too, exactly like the single
                          # `subagent` path — a batched child keeps goal_mode.
                          # STRICT parse (one helper): "false"/"0" is NOT set.
                          "goal_mode": _sj.goal_mode_flag(spec.get("goal_mode")),
                          # Operator (2026-12-17): a batched child may RECALL an
                          # existing one; surface the id + the marker so the card
                          # shows a recall, not a fresh spawn.
                          "subagent_id": spec.get("recall_id") or None,
                          "recalled": bool(spec.get("recall_id"))}
                if kind == "start":
                    _s_say = _say_for_sub()
                    if _s_say:
                        _say_sub_given[str(spec.get("id"))] = _s_say
                    on_event("tool.call", session=sess["id"], tool="subagent",
                             args=dict(_brief, sj=spec.get("id"),
                                       label=spec.get("label"),
                                       deps=spec.get("deps") or []), inline=True,
                             say=_s_say)
                    return
                _ok = spec.get("status") == "done"
                # 2026-12-14 (operator: a batch child killed by the anti-spin guard
                # showed `FAILED: SUBAGENT SJ6.1 (S1): ERROR` while the fold named the
                # real cause `no progress: ...`): the SJ hook dropped `spec["error"]`
                # and forwarded only a summary, so the chip lost the WHY. Carry the
                # subjob's own error (already computed by the scheduler) into the
                # frame's args and the persisted card, so the failed chip names it.
                _err = spec.get("error")
                _out = str(spec.get("result") or _err or "")[:4000]
                if _ok:
                    _record_delegated(state, "subagent", spec.get("label"),
                                      spec.get("subagent_id"), _out)
                on_event("tool.result", session=sess["id"], tool="subagent", ok=_ok,
                         exit_code=0 if _ok else 1, backend="subagent",
                         args=dict(_brief, sj=spec.get("id"),
                                   subagent_id=spec.get("subagent_id"),
                                   error=_err),
                         output=_out,
                         summary="subagent %s (%s): %s"
                                 % (spec.get("id"), spec.get("label") or "",
                                    "done" if _ok else "error"))
                try:
                    persist_tool_card(sess, "subagent", _ok,
                                      args=dict(_brief, sj=spec.get("id"),
                                                label=spec.get("label"),
                                                subagent_id=spec.get("subagent_id"),
                                                error=_err),
                                      result=_out, exit_code=0 if _ok else 1,
                                      error=_err,
                                      backend="subagent", node=node, after=after,
                                      say=_say_sub_card(spec))
                except Exception:  # noqa: BLE001
                    pass
            # JAG-662: pass THIS turn's emitter down, so a batched child's frames
            # carry the session (httpapi.py:710 stamps it) and reach the live
            # transcript instead of being dropped — the same wiring the single
            # `subagent` path has always had (session=sess["id"], agent.py:2605).
            ran = _sj.run(sess["id"], created["job"], hook=_sj_hook,
                          timeout=SUBAGENT_WAIT, on_event=on_event)
            _got_ids = set()
            for s in ran.get("subjobs") or []:
                _got_ids.add(str(s.get("id") or ""))
                results.append({"tool": "subagent",
                                "ok": s.get("status") == "done",
                                "obs": "SJ %s (%s) %s\n%s"
                                       % (s.get("id"), s.get("label"),
                                          s.get("status"),
                                          s.get("result") or s.get("error") or "")})
            # F3 (frontier upgrade round 2): the scheduler ACCEPTED every subjob at
            # create time, so every one must come back with an outcome. A batch that
            # silently returns fewer (D1, 2026-11-03: 2 in, 1 out, exit 0) hides lost
            # work behind a green turn. Name the missing subjob as a FAILURE instead
            # of dropping it from the observation; the check is the COUNT, never the
            # message.
            for _sid in (created.get("subjobs") or []):
                _sid = str(_sid)
                if _sid in _got_ids:
                    continue
                _label = (created.get("labels") or {}).get(_sid) or ""
                results.append({"tool": "subagent", "ok": False,
                                "obs": ("SJ %s%s: no outcome was recorded — the "
                                        "scheduler returned nothing for this subjob, "
                                        "so it is reported as FAILED instead of "
                                        "silently dropped"
                                        % (_sid, (" (%s)" % _label) if _label else ""))})
    if dispatch_items:
        # RETIRED (evo/retire-dispatch): the harness runs no delegation.
        # Each retired item fails loudly with the replacement spelling.
        for _it in dispatch_items:
            results.append({"tool": "dispatch", "ok": False,
                            "obs": ("dispatch is retired: use the `agentcall` tool "
                                    "(`agentcall.launch {\"agents\":[\"<A-id>\"],"
                                    "\"aim\":\"<subtask>\"}`)")[:CHAT_OBS_FULL]})
    lines = ["Batch of %d call(s) ran (tools: %d, subagents: %d, dispatches: %d)."
             % (len(tool_items) + len(sub_items) + len(dispatch_items),
                len(tool_items), len(sub_items), len(dispatch_items))]
    for r, obs in _fit_batch_observations(
            results, CHAT_TOOL_OBS_LIMIT,
            lambda t, o: offload_observation(sess, t, o)):
        lines.append("\n### %s %s\n%s"
                     % (r.get("tool"), "OK" if r.get("ok")
                        else ("BLOCKED" if r.get("blocked") else "FAILED"), obs))
    lines.append("\nContinue: call the next tool, delegate, or report the result.")
    return "\n".join(lines)


# JAG-93: post-turn reflection -> one append-only lesson in the memory store
# (self-improvement). A reflection must never break a turn: everything here is
# guarded and bounded, and a per-session cooldown keeps short bursts from
# spamming the store.
_REFLECT_LATEST = {}
_REFLECT_COOLDOWN = 90.0
# E-4 (2026-11-04): the distiller used to see the goal and the final answer only,
# so its lesson described the wording of an answer and could not see that a tool
# failed three times. The turn's tool cards already carry ok/error/exit_code; these
# bounds keep the extra block small enough for a 140-character lesson.
EVIDENCE_MAX = 12
EVIDENCE_CHARS = 140


def _tool_evidence(cards):
    """Compact `tool OK` / `tool FAILED …` lines from persisted tool cards (E-4).

    Bounded in count and length, tolerant of junk, never raises: this feeds a
    prompt, so a malformed card must cost its line, not the turn.
    """
    out = []
    try:
        for c in (cards or [])[:EVIDENCE_MAX]:
            if not isinstance(c, dict):
                continue
            tool = str(c.get("tool") or "").strip()
            if not tool:
                continue
            if c.get("ok"):
                out.append(tool + " OK")
                continue
            line = tool + " FAILED"
            code = c.get("exit_code")
            if code not in (None, ""):
                line += " (exit=%s)" % code
            err = " ".join(str(c.get("error") or "").split())
            if err:
                line += ": " + err[:80]
            out.append(line)
    except Exception:  # noqa: BLE001 — evidence is an optimisation, never a risk
        return []
    return [x[:EVIDENCE_CHARS] for x in out]


def maybe_reflect(sess, message, answer, used_tools, model=None, evidence=None,
                  team=None):
    """Distill one short reusable lesson after a tool-using turn.

    `evidence` (E-4) is `_tool_evidence()` of THIS turn's cards. When it is empty
    the prompt is byte-identical to the pre-E-4 one, so a turn with no cards
    behaves exactly as before. Returns the stored lesson string, or None.

    `team` is optional attribution metadata: when a non-empty string is given
    it is stored unchanged on the lesson record; when absent (None) the record
    is written exactly as before.
    """
    if not used_tools:
        return None
    now = time.time()
    if now - _REFLECT_LATEST.get(sess["id"], 0) < _REFLECT_COOLDOWN:
        return None
    try:
        from longrun.memory import memory
        body = "Goal: %s\nOutcome: %s" % (str(message)[:500], str(answer)[:800])
        lines = [str(x) for x in (evidence or []) if str(x).strip()]
        if lines:
            body += "\nTool evidence:\n" + "\n".join(lines)
        msgs = [{"role": "system", "content":
                 "You are the self-improvement module. Read the exchange and write "
                 "ONE short reusable lesson (a durable rule, a fix, a gotcha) for "
                 "future sessions. Max 140 characters. No preamble, no quotes, no markdown."},
                {"role": "user", "content": body}]
        # JAG-431r4: `router_stream` returns a 2-tuple (answer, think) — the old
        # 3-value unpack always raised ValueError, which the `except` swallowed, so
        # post-turn reflection (JAG-93) was silently dead. Unpack 2.
        lesson, _think = router_stream(
            msgs, model or default_model(), lambda ch, t: None, timeout=60,
            cancel=lambda: is_aborted(sess["id"]))
        lesson = (lesson or "").strip().strip('"').strip()
        if len(lesson) < 6 or len(lesson) > 400:
            return None
        # M1 (2026-11-04): the distilled lesson carries the workspace it was
        # learned in, so it is not injected into a DIFFERENT project's prompt.
        # A session with no workspace writes a global note, as before.
        memory.store("agent.note", lesson, session=sess["id"], source="reflect",
                     origin="reflect",  # JAG-447: provenance for segregation
                     trigger="experience",  # round 158: experience-to-procedure
                     workspace=(sess or {}).get("workspace") or "",
                     **({"team": str(team).strip()} if str(team or "").strip() else {}))
        _REFLECT_LATEST[sess["id"]] = now
        return lesson
    except Exception:  # noqa: BLE001 — reflection must never break a turn
        return None


# JAG-447: deterministic significance gate for the end-of-turn improvement pass.
# "Importance" is computed by the HARNESS (never by the model, which would inflate
# its own reward, cf. arXiv 2608.00017): many tools, an error, a user correction
# and long multi-step turns each add weight. Below IMPORTANCE_THRESHOLD the turn
# is only recorded in the audit ledger — no lesson is distilled.
_CORRECTION_RE = re.compile(
    r"^\s*(no|non|nope|sbagliato|errato|sbagli|wrong|instead|invece|"
    r"aspetta|stop|fermati|annulla)\b", re.IGNORECASE)


def _is_correction(message):
    """True when the user's message looks like a correction/redo of the agent."""
    return bool(_CORRECTION_RE.search(str(message or "")[:240]))


#: HA-6 (lot H): the correction number at which the harness says something. Three
#: is where the talk says a fourth helps little — the chat now carries two wrong
#: attempts the model keeps re-reading.
CORRECTION_REPEAT = 3
#: Words that carry no target ("wrong", "again", "please"), so two corrections of
#: the SAME thing match even when the wording changes.
_CORRECTION_STOP = {
    "the", "and", "for", "with", "you", "are", "not", "this", "that", "its",
    "from", "into", "your", "again", "still", "same", "wrong", "right", "use",
    "please", "non", "che", "gli", "una", "uno", "sono", "ancora", "sbagliato",
}


def _correction_tokens(text):
    """The content words of a correction — what it is ABOUT, not how it is phrased."""
    import re as _re
    words = _re.findall(r"[a-zA-Z0-9_]{3,}", str(text or "").lower())
    return {w for w in words if w not in _CORRECTION_STOP}


def _correction_similar(a, b):
    """Containment similarity of two correction targets, in 0..1.

    Containment (not Jaccard) on purpose: a third correction usually ADDS words
    ("still", "again", a file name) while keeping the target, and Jaccard would
    drop it below any sane threshold. Two shared content words are required, so a
    generic "no, that's wrong" never merges two unrelated targets.
    """
    if not a or not b:
        return 0.0
    inter = len(set(a) & set(b))
    if inter < 2:
        return 0.0
    return inter / float(min(len(a), len(b)))


def _note_correction(sess, message, cap=5):
    """Count this correction against the previous ones; (nth, target tokens).

    Mutates `sess["corrections"]` (bounded list) so the count survives the turn
    (`save_session`) and the pattern is visible after a reload. Returns (0, set())
    for a message that is not a correction. Deterministic, no model call.
    """
    if not _is_correction(message):
        return 0, set()
    tokens = _correction_tokens(message)
    if not tokens:
        return 0, set()
    rows = sess.get("corrections")
    if not isinstance(rows, list):
        rows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        prev = set(row.get("tokens") or [])
        if _correction_similar(tokens, prev) >= 0.6:
            row["count"] = int(row.get("count") or 1) + 1
            # Keep the union: the target grows as the operator adds detail.
            row["tokens"] = sorted(tokens | prev)
            sess["corrections"] = rows
            return int(row["count"]), sorted(tokens | prev)
    rows.append({"tokens": sorted(tokens), "count": 1})
    sess["corrections"] = rows[-cap:]
    return 1, sorted(tokens)


def _third_correction_note(target):
    """HA-6: what to say at the third correction on the same point.

    Advice, never an action: the harness does not reset the session and does not
    write the rule — both are the operator's call, and a silent reset would throw
    away the work.
    """
    what = ", ".join([t for t in (target or []) if t][:6]) or "the same point"
    return (
        "[harness] correction repeat %d/%d on the same point (%s). "
        "A fourth correction in this chat mostly re-reads the two wrong attempts. "
        "Two cheaper moves: (1) if this is something it always gets wrong, add ONE "
        "line to the rules file (global or project) so it survives this session; "
        "(2) start a clean session with a single message written better, carrying "
        "what you just learned. Nothing was reset — this is advice."
        % (CORRECTION_REPEAT, CORRECTION_REPEAT, what))


def _turn_importance(used_tools=0, errored=False, corrected=False, steps=0):
    """Deterministic 0..~20 importance score for a finished turn (JAG-447)."""
    try:
        n = len(used_tools or [])
    except TypeError:
        n = int(used_tools or 0)
    score = min(n, 8)
    if errored:
        score += 6
    if corrected:
        score += 5
    if int(steps or 0) >= 3:
        score += 2
    return score


def _gate_observation(tool, res):
    """(observation, card_error) for a call that did NOT execute (F-1, 2026-11-04).

    Live incident: agent A1 asked the shell to shut the Windows PC down. The global
    `deny` list refused it — correctly — but the observation was built from
    `observation -> error -> status`, and a block carries its reason in `reason`, so
    the model read the single word "blocked" and the card was saved with an empty
    error. Nothing appears in the approvals panel for a hard rule (there is no
    decision to take), which is exactly why the reason must be visible HERE.

    Returned strings are byte-identical to the previous inline wording for the
    pending/expired/denied cases, so nothing but the blocked case changes.
    """
    status = str((res or {}).get("status") or "")
    rec = (res or {}).get("approval") or {}
    reason = str((res or {}).get("reason") or "").strip()
    if status == "blocked":
        return (("Action '%s' BLOCKED by the harness policy: %s. It was NOT executed. "
                 "A hard rule has no approval to grant, so repeating the same call "
                 "cannot work — change the command or the policy."
                 % (tool, reason or "no reason given")),
                reason or ("blocked: %s" % tool))
    if status in ("pending", "expired"):
        return (("Action '%s' NOT executed: approval %s (id %s). The card is "
                 "in the chat: the user can approve it and retry, or tell me "
                 "to proceed. Do NOT repeat the same call now; continue "
                 "with something else or explain to the user what is needed."
                 % (tool, status, rec.get("id", "?"))), "")
    if status == "denied":
        return ("Action '%s' DENIED by the user." % tool, "")
    return "", ""


def _improvement_pass(sess, message, answer, used_tools, work_steps, model, meta,
                      evidence=None, cards=None):
    """JAG-447: the EFFECTIVE end-of-turn self-improvement loop.

    Replaces the old cosmetic ``improve.nudge`` (which the model never saw and
    which offered the user nothing to click). Deterministically, and without ever
    breaking the turn, it:

      1. gates on a harness-computed importance score (tools/error/correction);
      2. distills ONE reusable lesson into memory when the turn is significant
         (Reflexion / Generative-Agents pattern; provenance origin=reflect);
      2b. stores the turn's WHERE/VERIFY anchors (CO-3, `memory/anchors.py`) — no
         model call and no importance gate: a small turn that edited one file is
         exactly what the next session needs;
      3. on a HIGH-SIGNAL turn (an error or a user correction with real tool
         use) mines repeated tool sequences into skill PROPOSALS (the skills miner);
      4. records everything in the audit LEDGER (what changed, and who did it);
      5. emits an ENRICHED ``improve.nudge`` carrying what was actually written.
    """
    try:
        from longrun.util import improve as improve_mod
        errored = bool((meta or {}).get("error"))
        corrected = _is_correction(message)
        n_tools = len(used_tools or [])
        importance = _turn_importance(used_tools, errored, corrected, work_steps)
        wrote = []
        # JAG-451: honour the per-category approval policy (Settings ▸ Tools &
        # approvals). DENIED skips the artifact; AUTO runs the full pipeline for
        # skills (only VERIFIED ones install); anything else drafts/proposes.
        k_mem = improve_mod.approval_kind("memory")
        k_skills = improve_mod.approval_kind("skills")
        # 2. distill a lesson (maybe_reflect is cooldown-guarded, never raises)
        if used_tools and importance >= improve_mod.IMPORTANCE_THRESHOLD and k_mem != "denied":
            lesson = maybe_reflect(sess, message, answer, True, model, evidence=evidence)
            if lesson:
                from longrun.memory import memory as _memory
                wrote.append({"kind": "memory", "origin": "reflect",
                              "summary": lesson,
                              # CO-2: the ONE owner of the filename, so the ledger
                              # names the file an ablation arm actually wrote.
                              "path": _memory.path_for("agent.note")})
        # 2b. the WHERE/VERIFY anchors of this turn (CO-3). Deterministic, no
        # model call, and deliberately NOT behind the importance gate: a small
        # turn that edited one file is exactly what the next session needs.
        if cards and k_mem != "denied":
            from longrun.memory import anchors as _anchors
            from longrun.memory import memory as _memstore
            note = _anchors.remember(sess, cards)
            if note:
                wrote.append({"kind": "memory", "origin": "anchor", "summary": note,
                              "path": _memstore.path_for("repo.anchor")})
        # 3. cross-trajectory abstraction on a high-signal turn
        if (errored or corrected) and n_tools >= 3 and k_skills != "denied":
            for p in improve_mod.mine_once(note="auto: %s" % sess.get("id", ""),
                                           evolve=(k_skills == "auto")):
                wrote.append({"kind": "proposal", "origin": "mining",
                              "summary": os.path.basename(str(p)),
                              "path": str(p)})
        # 4. audit ledger (always, so the changelog is complete)
        rec = improve_mod.ledger_add(
            "turn", origin="harness", session=sess.get("id", ""),
            importance=importance, tools=n_tools, errored=errored,
            corrected=corrected, wrote=wrote,
            summary="importance=%d tools=%d error=%s correction=%s"
                    % (importance, n_tools, errored, corrected))
        # 5. enriched event for the WebUI (what happened, not a vague hint)
        publish("improve.nudge", session=sess.get("id"),
                importance=importance, wrote=wrote, ledger=rec.get("id"),
                hint=(("turn importance %d — %d artifact(s) written"
                       % (importance, len(wrote))) if wrote else
                      ("turn importance %d — nothing persisted" % importance)))
    except Exception:  # noqa: BLE001 — the loop must never break a turn
        pass


#: SL-6: `/<name>` is resolved ANYWHERE in the message, not only at position 0.
#: The composer's skill menu INSERTS the token into the text ("pick one to insert
#: /<name> into the message"), so the leading-only rule silently dropped the skill
#: the operator had just picked (live: "… with the /scientist-world , then propose"
#: reached the model as plain prose). A UI command is not a skill and stays as
#: written; an unknown token is prose and is never touched.
_SKILL_SLASH_RE = re.compile(r"(^|\s)/([A-Za-z0-9_.\-:]+)")
# The tokens the composer OWNS. This used to be a hand-typed copy of the command
# table and had drifted: `status`, `new`, `context`/`ctx` and `restart` were missing,
# so those built-ins were resolved as skill activations when typed with arguments
# (`/context now`) while the composer showed them as commands. `core/slash.RESERVED`
# is the ONE catalogue (the same set user commands may not shadow) — read it, never
# a second list.
from longrun.core.slash import RESERVED as _SLASH_RESERVED  # noqa: E402
_UI_SLASH_TOKENS = set(_SLASH_RESERVED)


def apply_skill_slash(message, unresolved=None):
    """JAG-109: `/<name>` → injects each REAL skill's SKILL.md into the prompt.

    It does not modify the saved history (stays `/name rest`); the injection is
    transient and applies only to this turn. Every resolved token is consumed
    inside the user text while its activation block is prepended, so a skill named
    mid-message works exactly like a leading one.

    a81b48468504: `/plugin:<name>` resolves to the installed plugin's bounded manifest
    (name, description, members and paths), so the whole plugin can be called
    without flooding the context with every member SKILL.md.

    Custom /commands (data/commands.yaml) expand the same way: the token is
    consumed and the stored prompt is prepended as a COMMAND ACTIVATION block,
    so the composer macro and the agent see the same prose.

    `unresolved` (optional) is the pattern-2 fallback TRACE hook. When a LEADING
    `/<token>` resolves to no UI command, plugin, user command or skill, the
    token is appended to this caller-supplied list so the caller can RECORD the
    miss (a named branch + a durable trace). The message itself is returned
    UNCHANGED — an unknown token is still plain prose, never a repair, and a
    mid-message `/path` (which is not a command attempt) is never reported.
    """
    if not message or "/" not in message:
        return message
    try:
        from longrun.memory import skills as skills_mod
    except Exception:  # noqa: BLE001 — the injection must never break a turn
        return message
    found, seen, plug_blocks = [], set(), set()

    def _resolve(m):
        token = m.group(2)
        low = token.lower()
        # `(^|\s)` captures "" for a token that OPENS the message, the whitespace
        # otherwise — only an opening token is an attempted command invocation.
        leading = m.group(1) == ""

        def _miss():
            if leading and unresolved is not None:
                unresolved.append(token)
            return m.group(0)

        if low in _UI_SLASH_TOKENS:
            return m.group(0)              # a UI command, not a skill
        if low.startswith("plugin:"):
            name = token.split(":", 1)[1].strip()
            try:
                from longrun.core import slash as _slash
                block = _slash.plugin_block(name)
            except Exception:  # noqa: BLE001 — an unknown plugin is prose
                block = ""
            if not block:
                return _miss()
            key = "plugin:" + name.lower()
            if key not in plug_blocks:
                plug_blocks.add(key)
                found.append({"plugin_block": block})   # ordered with skills
            return "\n" if m.group(1) == "\n" else ""
        # Operator-defined /commands first: same token space as skills, but the
        # store is the single owner (core/commands). Aliases resolve too.
        try:
            from longrun.core import commands as _cmds
            entry = _cmds.get(token)
            if entry is None:
                for row in ((_cmds.list_commands() or {}).get("commands") or []):
                    aliases = [str(a).lower() for a in (row.get("aliases") or [])]
                    if low in aliases and str(row.get("name") or "").strip().lower():
                        entry = row
                        break
            if entry:
                key = "cmd:" + str(entry.get("name") or low).lower()
                if key not in seen:
                    seen.add(key)
                    found.append({"command": entry})
                return "\n" if m.group(1) == "\n" else ""
        except Exception:  # noqa: BLE001 — commands must never break a turn
            pass
        try:
            sk = skills_mod.get_skill(token)   # case-insensitive (SL-6)
        except Exception:  # noqa: BLE001
            return m.group(0)
        if not sk:
            return _miss()                 # unknown token = prose (recorded when leading)
        key = str(sk.get("name") or token).lower()
        if key not in seen:
            seen.add(key)
            found.append(sk)
        # consume the token AND the whitespace that introduced it; a line break
        # is kept so the message's own shape survives.
        return "\n" if m.group(1) == "\n" else ""

    rest = _SKILL_SLASH_RE.sub(_resolve, message)
    if not found:
        return message
    blocks = []
    for sk in found:
        if sk.get("plugin_block"):
            blocks.append(sk["plugin_block"])
            continue
        if sk.get("command"):
            entry = sk["command"]
            prompt = str(entry.get("prompt") or "")[:8192]
            blocks.append("COMMAND ACTIVATION — '/%s' (operator-defined; follow these instructions for this turn)\n\n"
                          "%s" % (entry.get("name") or "command", prompt))
            continue
        body = (sk.get("content") or "")[:20000]
        rel = sk.get("path") or ""
        skill_dir = (os.path.dirname(os.path.abspath(os.path.join(REPO, rel)))
                     if rel else "")
        hint = ""
        if skill_dir:
            hint = (
                "SKILL_DIR (absolute path of this skill \u2014 use it as the skill ROOT; "
                "replace ${CLAUDE_SKILL_DIR} / ${SKILL_DIR} / $SKILL_DIR with it, and "
                "resolve every relative path in the instructions below against it). "
                "DO NOT search the filesystem for the script: it is right here.\n"
                "SKILL_DIR: %s\n\n" % skill_dir)
        blocks.append("SKILL ACTIVATION \u2014 '%s' (follow these instructions for this turn)\n\n"
                      "%s%s" % (sk.get("name") or "skill", hint, body))
    return "\n\n".join(blocks) + "\n\n---\nUSER: %s" % rest.strip()


# JAG-417: image attachments. The composer serializes an image attachment as a
# `- file: <absolute path>` line inside the user message; a vision model never
# saw the pixels (only the path). Detect those lines, read+base64 the real image
# files, and turn the CURRENT user turn into OpenAI multimodal content blocks.
_IMAGE_EXTS = imageprep.IMAGE_EXTS
# 2027-01-01 (operator, live session 65a627): a path NAMED INSIDE A SENTENCE
# ("take that file /home/x/shot.png and look at it") was never extracted — the old
# scan accepted a path only when it sat ALONE on its line (optionally after
# `-`/`*`/`file:`), so the turn reached the model with no pixels, the model said
# the truth ("I cannot look at it") and the operator read a refusal. ONE rule now:
# any absolute path of an EXISTING image file, wherever it appears. The extension
# set is derived from `_IMAGE_EXTS` (one truth); the leading boundary stops a
# URL's tail (`https://host/a.png`, `file:///…`) from reading as a local path.
_IMAGE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9/])"
    r"/[^\s\"'`()\[\]{}<>|,;:!?]*\.(?:%s)(?![A-Za-z0-9])"
    % "|".join(sorted(e.lstrip(".") for e in _IMAGE_EXTS)),
    re.IGNORECASE)


def _extract_image_paths(text):
    """Absolute local image paths named ANYWHERE in `text`.

    JAG-461/2027-01-01: a path counts wherever it sits — bare on its own line,
    after `- file:` / `- `, or inside a sentence. Every candidate must be an
    EXISTING file with a known image extension; duplicates are dropped and the
    order of appearance is kept. Nothing is ever invented: a path with no file
    behind it yields no candidate.
    """
    out = []
    if not isinstance(text, str):
        return out
    for line in text.splitlines():
        for m in _IMAGE_PATH_RE.finditer(line):
            cand = m.group(0)
            if not os.path.isabs(cand):
                continue
            # ONE usability rule (`imageprep.is_image`): existing file + known
            # extension — the same gate the `image.view` tool applies.
            if imageprep.is_image(cand) and cand not in out:
                out.append(cand)
    return out


def _image_content_blocks(text, paths):
    """[text block] + one image_url block per readable, in-budget image path.

    2027-01-01 (operator, live 65a627): a ~1.2 MB screenshot rode the turn byte for
    byte and the reasoning model burned its whole envelope on the pixels (309.5 s /
    29 rounds / 646 k tokens for one image). Every image now goes through
    `model.imageprep` FIRST — long side scaled down, JPEG re-encoded (config/
    images.yaml, never hardcoded) — from the SAME atoms; the file on disk is never
    touched. Preparation is best effort: a disabled config, a missing tool, a
    failed run or an image that came out no smaller all fall back to the ORIGINAL
    bytes, and an unusable file yields no block (the caller's note still says so).
    """
    blocks = [{"type": "text", "text": text}]
    for p in paths:
        try:
            got = imageprep.data_url(p)
        except Exception:  # noqa: BLE001 — preparation must never cost the attachment
            got = None
        if not got:
            continue
        blocks.append({"type": "image_url", "image_url": {"url": got["url"]}})
    return blocks


def _vision_surrogate(paths, with_reason=False):
    """Machine captions for `paths` from the CONFIGURED vision model, or None.

    A session whose model cannot read pixels must still be USABLE, not merely
    told it is blind (2027-01-01: the operator's screenshots reached a text-only
    session and the harness only appended a note TO THE MODEL — the operator saw
    nothing and the agent answered about images it never saw). The harness asks
    the `vision` role (config/routing.yaml, else config/index.yaml
    `image_caption_model`) for a factual description plus a verbatim transcription
    of the visible text, and hands that TEXT to the turn. No model is hardcoded:
    with nothing configured this returns None and the caller warns instead.

    `with_reason=True` returns `(captions, reason)`: `reason` is "" when there is
    nothing to blame (no surrogate configured) and names the REAL cause when a
    configured surrogate failed (HTTP status, timeout, empty answer). Without it
    the notice claimed `routing.vision_model` was empty while it was pinned —
    autodebug 20270101-1712 filed a wrong cause and kept re-filing.
    """
    def _done(caps, why):
        return (caps, why) if with_reason else caps
    try:
        from longrun.model import routing as _routing
        from longrun.model import vision as _vision
        ref = _routing.vision_model()
    except Exception as exc:  # noqa: BLE001 — vision is optional, never a failure
        return _done(None, "the vision surrogate could not be resolved: %s" % (exc,))
    if not ref:
        return _done(None, "")
    out, why = [], ""
    for p in paths:
        try:
            cap, why_one = _vision.caption_ex(p, ref)
            cap = str(cap or "").strip()
        except Exception as exc:  # noqa: BLE001 — a caption is an enhancement
            cap, why_one = "", "the caption call raised: %s" % (exc,)
        if cap:
            out.append((p, cap))
        elif why_one and not why:
            why = why_one
    if out:
        return _done(out, "")
    return _done(None, "the configured vision surrogate %r FAILED: %s"
                 % (ref, why or "no reason reported"))


def _surrogate_with_reason(paths):
    """`(captions, reason)` from `_vision_surrogate`, honouring a monkeypatch.

    A test or a Matrix overlay may replace `_vision_surrogate` with a ONE-arg
    callable; that shape still works and reports no reason (the generic notice).
    """
    try:
        import inspect as _inspect
        params = list(_inspect.signature(_vision_surrogate).parameters.values())
        takes_reason = any(p.name == "with_reason" or p.kind == p.VAR_KEYWORD
                           for p in params)
    except Exception:  # noqa: BLE001 — an unreadable signature is the old shape
        takes_reason = False
    if not takes_reason:
        # a one-arg monkeypatch (a test, a Matrix overlay): still works, no reason
        return _vision_surrogate(paths), ""
    got = _vision_surrogate(paths, with_reason=True)
    if isinstance(got, tuple) and len(got) == 2:
        return got
    return got, ""


#: (session, image set, reason) already announced — one notice per distinct
#: degradation, never one per model call of the same turn.
_VISION_NOTIFIED = set()


def _vision_notice(sess, paths, model_ref, why, autodebug=True, cause=None,
                   fix_dir=None):
    """Harness-side, deterministic observability for image attachments.

    The harness OBSERVES an outcome the operator can act on, instead of trusting
    the model to confess: a user-visible notice (`harness.inject`,
    inject_kind="vision") so the degradation is SEEN in the chat, and — when the
    operator's images reached the turn as text with no surrogate — an autodebug
    entry, so the class is tracked until a vision model is configured.
    Best-effort by design: observability must never break a turn.
    """
    sid = str((sess or {}).get("id") or "")
    key = (sid, tuple(paths), why)
    if key in _VISION_NOTIFIED:
        return
    _VISION_NOTIFIED.add(key)
    msg = ("%d image attachment(s) — this session's model '%s' cannot read image "
           "pixels (%s), so the images reached the turn as TEXT only."
           % (len(paths), model_ref or "?", why))
    try:
        from longrun.core import events as _events
        _events.publish("harness.inject", session=sid, inject_kind="vision",
                        text=HARNESS_MARK + msg, role="user")
    except Exception:  # noqa: BLE001 — a notice must never break a turn
        pass
    try:
        if sess:
            from longrun.memory.stores import persist_inject as _persist
            _persist(sess, "vision", HARNESS_MARK + msg)
    except Exception:  # noqa: BLE001 — a notice must never break a turn
        pass
    if not autodebug:
        return
    try:
        _register_autodebug_crossing(
            sid,
            "vision-attachment-not-delivered-%s"
            % (re.sub(r"[^a-z0-9]+", "-", str(model_ref or "unknown").lower())
               .strip("-") or "unknown"),
            1,
            "Image attachment reached a session that cannot read its pixels",
            msg,
            "model=%s; attachments=%s; reason=%s"
            % (model_ref or "?", ", ".join(paths)[:300], why),
            "The agent reasons about images it never saw and the operator learns "
            "it only from the chat text — a silent degradation.",
            cause or ("The session model is not vision-capable and no vision "
                      "surrogate is configured (`routing.vision_model` empty)."),
            fix_dir or ("Pin a `vision` role in config/routing.yaml (or config/index.yaml "
                        "image_caption_model) so the harness can caption attachments "
                        "instead."),
            "assemble_turn/_inject_vision_blocks",
            failure_mode="incomplete_verification")
    except Exception:  # noqa: BLE001 — registering must never break a turn
        pass


#: (session, why) already announced — one notice per distinct reasoning retry.
_REASONING_RETRY_NOTIFIED: set = set()


def _reasoning_retry_notice(sess, why, model=None):
    """The operator-visible witness that a reasoning retry really fired.

    Mandate B (2027-01-01): a heavy attachment — a 1.2 MB screenshot — makes a
    reasoning model spend the WHOLE completion envelope on the pixels, so the reply
    comes back empty with `finish_reason=length` and the harness silently asks the
    same model to think less. Buried as one more `harness → LLM` chip, that retry is
    invisible to the operator, who sees only a turn that cost minutes. This publishes
    the SAME observability the vision/fallback notices use (`harness.inject` with a
    notice kind, persisted so a reload keeps it). Best effort: a notice must never
    break a turn. ONE notice per (session, why).
    """
    sid = str((sess or {}).get("id") or "")
    key = (sid, str(why or ""))
    if key in _REASONING_RETRY_NOTIFIED:
        return
    _REASONING_RETRY_NOTIFIED.add(key)
    msg = ("%s produced no answer because %s — the harness asked it once more to "
           "think less and emit the result (reasoning retry)."
           % (model or "the model", why or "its reply held no answer"))
    try:
        from longrun.core import events as _events
        _events.publish("harness.inject", session=sid,
                        inject_kind="reasoning-retry",
                        text=HARNESS_MARK + msg, role="user")
    except Exception:  # noqa: BLE001 — a notice must never break a turn
        pass
    try:
        if sess:
            from longrun.memory.stores import persist_inject as _persist
            _persist(sess, "reasoning-retry", HARNESS_MARK + msg)
    except Exception:  # noqa: BLE001 — a notice must never break a turn
        pass


def _vision_delivery(paths, model, sess=None):
    """THE ONE vision-delivery subroutine (A+): `paths` -> `(blocks, note)`.

    Every door that hands this turn an image routes through here — the message
    ATTACHMENT, a path written in PROSE (JAG-461), and the `image.view` TOOL the
    agent calls mid-turn. One path, three entries: the preparation of point B
    (`model.imageprep`) and the branch of THIS turn's model are identical, so a
    screenshot the agent found with its own tools becomes visible exactly like an
    attachment.

    Returns the `image_url` blocks to append (possibly empty) and the harness NOTE
    the model must be told (possibly ""). A model that cannot read pixels never
    degrades SILENTLY: the configured vision SURROGATE describes each image, else
    the operator gets a notice and the model is told plainly that it cannot see.
    Nothing is ever invented.
    """
    if not paths:
        return [], ""
    try:
        eff_model = model or routing.pick("chat") or default_model()
        can_see = bool(model_supports_vision(eff_model))
    except Exception:  # noqa: BLE001 — never block a turn on vision detection
        eff_model, can_see = model, False
    if not can_see:
        sur, sur_why = _surrogate_with_reason(paths)
        if sur:
            body = "\n".join(
                "--- image %d: %s (machine caption — not pixels) ---\n%s"
                % (i + 1, p, cap) for i, (p, cap) in enumerate(sur))
            _vision_notice(sess, paths, eff_model,
                           "described by machine captions (text, not pixels)",
                           autodebug=False)
            return [], ("\n\n[harness] %d image attachment(s). This session's model (`%s`) "
                        "cannot read image pixels, so the harness had a vision model "
                        "describe each one. The MACHINE CAPTIONS below are your ONLY view "
                        "of the images — text, not the pixels themselves, so they may miss "
                        "or misread details. Use them, and say plainly that they are "
                        "captions.\n%s" % (len(paths), eff_model or "?", body))
        # JAG-461: when the harness CANNOT deliver the pixels, say so to the model in
        # the turn itself. Otherwise a text-only session guesses (the live answer
        # "non ho capacità vision, mmproj va configurato" invented a cause). The image
        # stays a path the model cannot read; the note makes that explicit and the
        # model stops pretending.
        if sur_why:
            # A surrogate IS configured and it FAILED: say which, never blame an
            # empty config (autodebug 20270101-1712 recorded the wrong cause).
            _vision_notice(
                sess, paths, eff_model,
                "the vision surrogate failed (%s)" % sur_why,
                cause=("The session model is not vision-capable and the configured "
                       "vision surrogate failed: %s" % sur_why),
                fix_dir=("Fix the vision provider (quota, key, endpoint, timeout) so "
                         "the surrogate can describe attachments again."))
            return [], ("\n\n[harness] %d image attachment(s) detected, but the harness cannot "
                        "deliver image pixels to this session's model (`%s` is not marked "
                        "vision-capable) AND the configured vision surrogate could not "
                        "describe them: %s. You CANNOT see these images — say so plainly and "
                        "never invent a description. Do NOT search the knowledge base for "
                        "their text and do NOT run OCR/shell tools on them: the harness does "
                        "not index images and any OCR guess would be a fabrication."
                        % (len(paths), eff_model or "?", sur_why))
        _vision_notice(sess, paths, eff_model,
                       "no vision-capable model and no vision surrogate configured")
        return [], ("\n\n[harness] %d image attachment(s) detected, but the harness cannot "
                    "deliver image pixels to this session's model (`%s` is not marked "
                    "vision-capable). You CANNOT see these images — say so plainly and never "
                    "invent a description. Do NOT search the knowledge base for their text and "
                    "do NOT run OCR/shell tools on them: the harness does not index images and "
                    "any OCR guess would be a fabrication. To let the agent read them, switch "
                    "this session to a vision-capable model." % (len(paths), eff_model or "?"))
    blocks = _image_content_blocks("", paths)[1:]
    if not blocks:
        # JAG-466: the model IS vision-capable, but every attachment was unusable
        # (unreadable file, unsupported type, or over the size cap). Returning the
        # message silently left the model free to invent a description of a picture it
        # never received — the same failure the text-only note below prevents.
        _vision_notice(sess, paths, eff_model,
                       "vision-capable model, but every attachment was unusable")
        return [], ("\n\n[harness] %d image attachment(s) were detected but could NOT be "
                    "attached (unreadable file, unsupported type, or larger than the %d MiB "
                    "cap). You did NOT receive them — say so plainly and never invent a "
                    "description." % (len(paths), imageprep.max_bytes_mib()))
    if len(blocks) < len(paths):
        return blocks, ("\n\n[harness] %d of %d image attachment(s) could not be attached "
                        "(unreadable/oversized); do not describe the missing one(s)."
                        % (len(paths) - len(blocks), len(paths)))
    return blocks, ""


def _inject_vision_blocks(msgs, model, sess=None):
    """Give the CURRENT user message multimodal blocks when the model can see.

    Conservative on every axis: no image paths, a text-only model, or any bad
    file leaves `msgs` untouched (the plain-text note still reaches the model).
    The delivery itself is `_vision_delivery` — the ONE subroutine every door
    (attachment, prose path, `image.view` tool) shares.
    """
    if not msgs:
        return msgs
    last = msgs[-1]
    if not isinstance(last, dict) or last.get("role") != "user":
        return msgs
    text = last.get("content")
    if not isinstance(text, str):
        return msgs
    paths = _extract_image_paths(text)
    if not paths:
        return msgs
    if any(m in text for m in ("You CANNOT see these images",
                               "could NOT be attached",
                               "cannot read image pixels",
                               "machine caption \u2014 not pixels")):
        # Already processed (a vision note / surrogate caption is appended):
        # mid-turn re-entry on every model call must stay idempotent, never
        # re-caption or stack a second note. The markers are the exact notes
        # this function appends, never a bare substring of free text.
        return msgs
    blocks, note = _vision_delivery(paths, model, sess)
    out = list(msgs)
    if not blocks:
        if not note:
            return msgs
        out[-1] = dict(last, content=text + note)
        return out
    out[-1] = dict(last, content=[{"type": "text", "text": text + note}] + blocks)
    return out


#: The tool that is the THIRD door of the vision delivery — its module is
#: `tools/promoted/image.py`, the schema key is its canonical name.
VISION_TOOL = "image.view"


def _attach_tool_vision(msgs, tool, sub, model, sess=None):
    """A+ door 3: `image.view` delivers the SAME pixels as an attachment.

    The tool only RESOLVES and VALIDATES the path (an honest error on a missing or
    non-image file); the pixels come from `_vision_delivery`, the identical
    subroutine the attachment and the prose path use — same `model.imageprep`
    preparation, same vision/surrogate/blind branch of THIS turn's model. The
    blocks ride the observation message the harness just appended, so the model
    sees the image inside the conversation exactly as if the operator attached it.
    Best effort: a delivery that cannot happen leaves the text observation alone.
    """
    if str(tool) != VISION_TOOL or not isinstance(sub, dict):
        return msgs
    if not sub.get("ok") or sub.get("error"):
        return msgs
    path = str(sub.get("path") or "").strip()
    if not path:
        return msgs
    blocks, note = _vision_delivery([path], model, sess)
    if not blocks and not note:
        return msgs
    if not msgs or not isinstance(msgs[-1], dict):
        return msgs
    last = msgs[-1]
    base = last.get("content")
    text = base if isinstance(base, str) else ""
    out = list(msgs)
    if blocks:
        out[-1] = dict(last, content=[{"type": "text", "text": text + note}] + blocks)
    else:
        out[-1] = dict(last, content=text + note)
    return out


def _last_user_text(history):
    """The most recent USER message text in `history` (a str, or a content-block list)."""
    for m in reversed(list(history or [])):
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return " ".join(str(b.get("text") or "") for b in c if isinstance(b, dict))
    return ""


def user_turn_context(session_id=None, sess=None, history=None):
    """The per-turn blocks that ride the CURRENT user message, in send order.

    Two kinds of text are VOLATILE — they change between turns by design — so they
    never enter the system prompt (see `prompt.SECTIONS`):
      * the memory index (`prompt.memory_block`), rewritten whenever a lesson or a
        user fact is stored;
      * the live task list (`state_block`, JAG-276).
    Putting them here keeps the system prompt + committed transcript byte-stable
    across turns, so the provider's prefix cache survives and the chat does not
    re-publish the whole prompt on every memory write (2026-11-10).

    2026-11-10 (second pass): the history is append-only now (`wire`), so a block
    that is ALREADY in it byte-identically does not need to be sent again — the
    model still sees it, and repeating it only grows the window (~1.7k tokens per
    turn measured). `history` is the transcript the turn builds on; a block is
    skipped only when its EXACT text is already there, so a changed list or a new
    memory is always sent, and a compaction (which removes the old copy) brings it
    back by itself. No memo, no second truth.

    ONE owner: `assemble_turn` and the context meter (`httpapi.context_usage`) both
    call this, so what is measured is what is sent.
    """
    parts = []
    # 2026-12-11: SURFACE the skills that match the CURRENT request, so the model does
    # not have to DECIDE to search (measured: it usually does not). Per-turn + user
    # turn only, so the system prompt stays cache-stable; the CORE skills are still the
    # only ones injected in full (`mandatory_bodies`) — this block names the top matches.
    try:
        _msg = _last_user_text(history)
        if _msg:
            from longrun.memory import skills as _skills
            _sk = _skills.matching_skills_block(_msg)
            if _sk:
                parts.append(_sk)
    except Exception:  # noqa: BLE001 — a prompt block must never break a turn
        pass
    # 2026-12-12: the CLIENT editor's live view (selection, range, diagnostics) rides
    # the user turn like every other volatile block, so the system prompt stays
    # cache-stable. One-shot by nature: the TTL in `editorctx` retires a selection no
    # turn asked for, and the dedup below stops a byte-identical repeat.
    try:
        from longrun.agent import editorctx as _ed
        _edb = _ed.block((sess or {}).get("id") or session_id)
        if _edb:
            parts.append(_edb)
    except Exception:  # noqa: BLE001 — a context block must never break a turn
        pass
    try:
        from longrun.model import prompt as _prompt
        # CO-1: the memory index is scoped to the project the session works in —
        # a lesson written for another project is not this project's truth.
        _mem = _prompt.memory_block(sess, ws=(sess or {}).get("workspace"))
        if _mem:
            parts.append(_mem)
    except Exception:  # noqa: BLE001 — a prompt block must never break a turn
        pass
    try:
        _state = state_block(session_id=session_id)
        if _state:
            parts.append(_state)
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-14 (evo/research-upgrade): Freehand meter + EvoHint hints ride the
    # user turn like every other volatile block, so the system prompt stays
    # cache-stable. ONE owner (`prompt.meter_hint_block`); the context meter
    # counts it through the same call.
    try:
        from longrun.model import prompt as _prompt2
        _meter = _prompt2.meter_hint_block(
            sess, ws=(sess or {}).get("workspace"), history=None)
        if _meter:
            parts.append(_meter)
    except Exception:  # noqa: BLE001 — a prompt block must never break a turn
        pass
    # RSI.md §5: a failed self-evolution was rolled back and PRESERVED; the restored
    # harness must tell the agent WHICH error it produced and that it must fix it.
    # One owner (`core.evolution.boot_failure_block`), the watchdog wrote the record.
    try:
        from longrun.core import evolution as _evo
        _fail = _evo.boot_failure_block()
        if _fail:
            parts.append(_fail)
    except Exception:  # noqa: BLE001 — never break a turn over the record
        pass
    # 2026-12-08 (operator: "this shall never happen again"): a WebUI-only
    # breakage never rolls back (the server is up, the backend work is intact)
    # but the Architect must still be TOLD which import broke the bundle, or
    # the broken page sits until a human notices. Detect-only record, cleared
    # on heal or via `evolve` action `ack-webuifailure`.
    try:
        from longrun.core import webui_guard as _wg
        _wfail = _wg.failure_block()
        if _wfail:
            parts.append(_wfail)
    except Exception:  # noqa: BLE001 — never break a turn over the record
        pass
    # Round 168 (harness engineering, LangChain 2026-02-17): the session's FIRST
    # turn gets a small OBSERVED map of its workspace — root, top-level entries,
    # the project's own check. Discovery through `fs.read`/`shell` is error prone
    # and pays a wrong first guess; this is one scandir and stays out of the
    # system prompt (prefix cache). The same owner builds it, so the context
    # meter counts exactly the block the turn sends.
    try:
        if len((sess or {}).get("messages") or []) <= 1:
            from longrun.harness import env_card as _env
            _card = _env.build((sess or {}).get("workspace"))
            if _card:
                parts.append(_card)
    except Exception:  # noqa: BLE001 — a prompt block must never break a turn
        pass
    if history and parts:
        try:
            from longrun.model import context_engine as _ce
            # 2026-12-08 (measured on session `architect`, 279 messages, compacted
            # minutes before): the dedup used to test every block against ONE blob
            # built from the WHOLE history:
            #     _blob = "\n".join(wire_content(m) for m in history)
            #     parts = [p for p in parts if p not in _blob]
            # `state_block` is REBUILT each turn and embeds VOLATILE data (the live
            # task list, the goal pin, the harness-state line). A compaction
            # SUMMARIZES the old user turns into one synthetic message that quotes
            # large parts of that block, so `p not in _blob` became False for the
            # WHOLE ~12.5 KB block and it was DROPPED — the first turn after a
            # compact carried neither the standing rules nor the task list
            # (user_turn_context returned 2568 chars containing neither marker,
            # while state_block itself was 12528 chars).
            #
            # The saving this exists for is the MEMORY INDEX, which is stable across
            # turns. So the comparison is against the PREVIOUS USER TURN only: a
            # block is skipped when the turn immediately before already carried that
            # exact text, and a compaction summary — a DIFFERENT message with
            # different wording — can no longer swallow it. Volatile blocks are
            # therefore always re-sent, which is exactly what they are for.
            _prev_user = ""
            for _m in reversed(history or []):
                if isinstance(_m, dict) and _m.get("role") == "user":
                    _prev_user = str(_ce.wire_content(_m) or "")
                    break
            parts = [p for p in parts if p not in _prev_user]
        except Exception:  # noqa: BLE001 — never drop a block on a bad history
            pass
    return "\n\n".join(parts)


def assemble_turn(sess, message, tool_ctx=None, model=None, autonomous=False):
    """Assemble the exact message list SENT to the router for one chat turn.

    Context Assembly one-home: THIS is the single owner of turn context
    assembly. `context_engine.build` is its internal pipeline — never
    assemble a turn by calling `build` (or `retrieve`) from anywhere else;
    the one deliberate exception is the context METER in
    `core/httpapi.context_usage`, which builds with `retrieve_memory=False`
    only to measure, never to send.

    JAG-100: the caller has ALREADY appended the `user` turn to the session
    (JAG-51 contract), so we drop that stored copy and let `context_engine.build`
    append the (possibly autonomous-augmented) message exactly ONCE. Before this
    fix the same message was sent twice: harmless for a short prompt, but it
    DOUBLED a large pasted message (a 34.5k-token block reached the model as
    ~72k = 2x block + system). Returns (msgs, ctx_stats); ctx_stats is None when
    the context engine is unavailable (plain fallback).
    """
    if tool_ctx is None:
        tool_ctx = _server().chat_tool_context()
    sys = _server().chat_system_prompt(sess, tool_ctx, model=model)
    # 2026-12-25 (ReVERIFY-REGANTI, pattern 2): a LEADING '/token' that matches no
    # UI command, plugin, user command or skill used to fall into the generic loop
    # with NO trace. `apply_skill_slash` still leaves it as prose (the message is
    # never repaired), but it now REPORTS the miss here and it is RECORDED once per
    # turn as a durable `route.unmatched` event — the explicit fallback/escalation
    # path is the log, queryable after the fact.
    _unresolved = []
    eff_message = apply_skill_slash(message, unresolved=_unresolved)
    if _unresolved:
        try:
            from longrun.core import events as _events
            _events.publish("route.unmatched", session=(sess or {}).get("id"),
                            token=_unresolved[0])
        except Exception:  # noqa: BLE001 — a trace must never break a turn
            pass
    # The retrieval query is the user's OWN request — captured BEFORE the harness
    # blocks (skills, memory index, task list, meter) and the autonomous wrapper
    # are appended below. Ranking memories against the augmented message made
    # recall run against the memory index itself (2026-12-23). `build` ranks on
    # `query`, sends `message`.
    _query = eff_message
    if autonomous:
        eff_message = (
            "AUTONOMOUS GOAL MODE — accomplish the goal below end to end without "
            "asking for confirmation. FIRST emit todo.write with 2-8 steps, then "
            "execute them one by one with tools, marking each 'doing' and then "
            "'done' with evidence, then finish with a short plain-text summary."
            "\n\nIF THE GOAL IS ANSWERABLE FROM KNOWLEDGE ALONE (an arithmetic "
            "question, a definition, a yes/no) answer it DIRECTLY in plain prose "
            "— no todo.write, no tool calls, no evidence ceremony: a one-line "
            "answer needs no proof. Do NOT re-verify a fact you already know "
            "with repeated tool calls."
            "\n\nGOAL: " + str(message))
    # JAG-100: drop the just-stored user turn so it is never sent twice.
    # 2026-11-10 (prefix cache): a stored message that was SENT augmented carries
    # its wire text (`wire`), and the history must be rebuilt from THAT — otherwise
    # turn N's history differs from what turn N-1 sent and the provider re-prefills
    # the whole transcript (measured: 100% uncached at the first call of a turn).
    from longrun.model import context_engine as _ce
    stored = list(sess.get("messages", []))
    transcript = [dict(m, content=_ce.wire_content(m)) if isinstance(m, dict) else m
                  for m in stored]
    if transcript and transcript[-1].get("role") == "user":
        transcript = transcript[:-1]
    # JAG-276 / 2026-11-10: the live task list AND the memory index ride in the
    # CURRENT user turn (not the system prompt) so the whole system prompt + the
    # committed transcript stay cache-safe. A block already present in the history
    # is not repeated (see `user_turn_context`).
    _extra = user_turn_context(session_id=(sess or {}).get("id"), sess=sess,
                               history=transcript)
    if _extra:
        eff_message = eff_message + "\n\n" + _extra
    try:
        from longrun.model import context_engine
        msgs, ctx_stats = context_engine.build(
            sys, transcript, eff_message, budget_tokens=context_budget(model),
            workspace=(sess or {}).get("workspace"),
            manifest=(sess or {}).get("tool_cards"), query=_query)
        msgs = _inject_vision_blocks(msgs, model, sess=sess)
    except Exception:  # noqa: BLE001 — never block a turn on the context engine
        msgs = [{"role": "system", "content": sys}]
        msgs += [{"role": m["role"], "content": m["content"]}
                 for m in transcript[-20:]]
        msgs.append({"role": "user", "content": eff_message})
        msgs, ctx_stats = _inject_vision_blocks(msgs, model, sess=sess), None
    try:
        from longrun.core import matrix as _mtx
        t_msgs = _mtx.call_hook("agent", "transform_turn", sess, msgs, message, default=msgs)
        if isinstance(t_msgs, list) and t_msgs:
            msgs = t_msgs
    except Exception:  # noqa: BLE001
        pass
    # 2026-11-10 (prefix cache): record the EXACT text this stored user turn was
    # sent with, so the next turn can rebuild the same history byte for byte (see
    # `context_engine.wire_content`). Only for the message the caller just appended
    # — never a rewrite of an older turn — and only when the wire content is text
    # (a vision turn sends content blocks, which a later turn cannot reproduce).
    try:
        if (stored and isinstance(stored[-1], dict)
                and stored[-1].get("role") == "user"
                and stored[-1].get("content") == message
                and msgs and isinstance(msgs[-1], dict)
                and msgs[-1].get("role") == "user"
                and isinstance(msgs[-1].get("content"), str)
                and msgs[-1].get("content")):
            stored[-1]["wire"] = msgs[-1]["content"]
    except Exception:  # noqa: BLE001 — bookkeeping must never break a turn
        pass
    return msgs, ctx_stats


def publish_system_prompt(sess, msgs, on_event):
    """JAG-256/166: publish the assembled system prompt as ONE collapsed chip,
    and only when its text CHANGES. Returns True when a chip was published.

    The last published digest lives ON THE SESSION (`sess["sys_prompt_hash"]`),
    not in a module map: a process map is empty after every restart, so the first
    turn of each session re-announced a prompt the operator had already seen
    (2026-11-09: session 55a29fae70cb published the same hash at 19:29:33,
    19:30:36 and 19:31:48 across two restarts at 19:29:44 and 19:31:00). The
    digest is a stable SHA-1 of the SENT text — `hash()` is salted per process
    and would never match after a restart.

    The prompt itself is still sent to the model on every request (the chat API
    is stateless): this is a DISPLAY rule, never a context change.

    2026-12-07 (operator: *"il system prompt non ti è mai arrivato"*): the chip is
    now ALSO persisted, LATEST-ONLY, so a page reload rebuilds it — live-only left a
    reloaded chat with no system chip at all, and the session-side digest stopped it
    from ever re-firing.
    """
    try:
        if not msgs or msgs[0].get("role") != "system":
            return False
        text = msgs[0].get("content") or ""
        digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
        if sess.get("sys_prompt_hash") == digest:
            return False
        # Emit FIRST, remember second: if the publisher fails the digest is not
        # stored, so the next turn retries instead of losing the chip for good.
        on_event("harness.inject", session=sess.get("id"), inject_kind="system",
                 text=text, role="system")
        sess["sys_prompt_hash"] = digest
        # 2026-12-07 (operator: *"il system prompt non ti è mai arrivato"*): the chip
        # was LIVE-ONLY (`_inject` skips persisting `system`), so a page RELOAD never
        # rebuilt it — and because the dedupe digest lives ON the session, it never
        # re-fired either: the operator could not see the prompt that was sent. Persist
        # it, LATEST-ONLY (prior `system` injects are dropped first), so the rebuilt
        # chat always carries exactly ONE system chip — the current prompt — with no
        # per-change flood. The dedupe digest above still suppresses a repeat.
        try:
            sess["injects"] = [r for r in (sess.get("injects") or [])
                               if isinstance(r, dict) and r.get("kind") != "system"]
            persist_inject(sess, "system", text, after=0)
            # persist_inject first ADOPTS the disk injects (concurrent-append safety,
            # 07f1266a), which re-adds a prior system chip still on disk and undoes the
            # drop above — a reload then showed BOTH prompts (pin 5e2a0c3a38fe C). Prune
            # to the NEWEST system record, leaving every non-system inject untouched.
            _inj = sess.get("injects") or []
            _sys = [r for r in _inj
                    if isinstance(r, dict) and r.get("kind") == "system"]
            if len(_sys) > 1:
                _newest = _sys[-1]
                sess["injects"] = [r for r in _inj
                                   if r is _newest
                                   or not (isinstance(r, dict) and r.get("kind") == "system")]
                save_session(sess)
        except Exception:  # noqa: BLE001 — the chip must never break the turn
            pass
        return True
    except Exception:  # noqa: BLE001 — must never break the turn
        return False


def system_fingerprint(sess, tool_ctx=None, model=None):
    """SHA-1 fingerprint of the CURRENT system prompt (rules included).

    `assemble_turn` runs once at turn start, so a manual edit to a rules
    file mid-turn is invisible until the next turn. This helper re-reads
    `chat_system_prompt` (which re-reads rules from disk) and fingerprints
    it, so the keepgoing boundary can detect the change.
    """
    try:
        text = _server().chat_system_prompt(sess, tool_ctx, model=model) or ""
    except Exception:  # noqa: BLE001 — a fingerprint must never break a turn
        text = ""
    return hashlib.sha1(str(text).encode("utf-8")).hexdigest(), str(text)


def rules_fingerprint_changed(sess, prev_fp, tool_ctx=None, model=None):
    """Return (changed, new_fp, new_text) for the current system prompt."""
    fp, text = system_fingerprint(sess, tool_ctx=tool_ctx, model=model)
    if not prev_fp:
        return False, fp, text
    return (fp != prev_fp), fp, text


_system_fingerprint = system_fingerprint
_rules_fingerprint_changed = rules_fingerprint_changed


def _abort_label(reason):
    """The final chat line for an aborted turn, naming the REAL cause.

    2026-12-12 (operator, after a turn died at 19:34 while he pressed nothing:
    *"why this stop? I didn't stop it"*): `push_abort` used to carry no cause, so
    every abort rendered `⏹ Interrupted by the user.` — a dropped client socket,
    a session delete, a Telegram /stop and a delegated stop all accused the human.
    ONLY `stop`/`stop_all` (and an unknown cause, which must never invent a new
    accusation) keep the operator label; everything else says what happened.
    """
    _LABELS = {
        "client_gone": "⏹ turn stopped — the client that opened it disconnected.",
        "session_delete": "⏹ turn stopped — the session was deleted.",
        "session_clear": "⏹ turn stopped — the session was cleared.",
        "telegram_stop": "⏹ turn stopped — /stop on the Telegram channel.",
        "delegate_stop": "⏹ turn stopped — a delegated stop from another session.",
    }
    if reason in _LABELS:
        return _LABELS[reason]
    return "⏹ Interrupted by the user."


def model_fallback_notice(intended, used, state=None, reason=""):
    """The ONE line that tells the operator the answering model is not the asked one.

    `stream_with_fallback` walks the role's chain when the primary fails (2026-11-10:
    `dgx:nex-n25-mini-uncensored-q8` failed twice and the turn silently continued on
    `openrouter:z-ai/glm-5.3-flash`; the only trace was a global `model.fallback`
    event with no session). A reply produced by a different model than the one the
    session is configured with must be visible in THAT chat.

    `reason` (2026-12-03) is the WHY the primary did not answer (e.g. `HTTPError 403
    fatal`), passed by the caller from the failover hook — it turns "did not answer"
    into "did not answer (HTTPError 403)", so an operator whose configured model is
    forbidden by the key can see it instead of guessing.

    Returns "" when there is nothing to say: same model, or the same fallback was
    already announced in this turn (`state["used"]`, a per-turn dict). `state` is
    optional so the decision can be read without one.
    """
    try:
        if not intended or not used or str(intended) == str(used):
            return ""
        if isinstance(state, dict):
            if state.get("used") == used:
                return ""
            state["used"] = used
        _why = (" (%s)" % reason) if reason else ""
        return ("Model fallback \u2014 %s did not answer%s; this turn continues on %s."
                % (intended, _why, used))
    except Exception:  # noqa: BLE001 — a notice must never break a turn
        return ""


def _sync_compacted_turn(sess, msgs, turn_base, message, tool_ctx, model,
                         autonomous=False):
    """Adopt a manual compaction before the active turn next saves its history."""
    latest = _server().load_session(sess.get("id"))
    if not latest:
        return msgs, turn_base, None
    in_flight = list(msgs[turn_base:])
    sess.clear()
    sess.update(latest)
    rebuilt, stats = assemble_turn(sess, message, tool_ctx, model, autonomous)
    return rebuilt + in_flight, len(rebuilt), stats


# JAG-515: the task-list actions are a NAMESPACE like every other tool
# (`fs.read`, `shell.exec`, `git.run`), so the chat shows `todo.write` /
# `todo.update` / `todo.replan` in the SAME card structure and the tools panel
# groups them under one collapsible `todo` node. The pre-namespace spellings stay
# ACCEPTED aliases (old transcripts, the v0.6 taskgraph NDJSON path, and weak
# models that still emit the flat names) — `normalize_action` canonicalises them.
_TODO_ACTION_ALIASES = {
    "write_todos": "todo.write",
    "update_todos": "todo.update",
    "replan_todos": "todo.replan",
    # 2026-12-07 (measured in session sess-x): the HARNESS actions are printed in the
    # prompt as `todo.write`/`todo.update`/`todo.replan`, and a model that has been
    # reading the provider's WIRE tool list (`ns__action` — the only spelling the
    # native API accepts) echoes that spelling back in its textual JSON, as
    # `"todo__write"`. `_decode_wire_tool` rescues that for REGISTRY tools, but a
    # harness action is not in the registry, so every such call bounced as "That was
    # not a valid action" and burned a whole model round-trip: measured 2026-12-07 in
    # session sess-x, `todo__write` x3 in a row, each answered by the SAME retry text.
    # Same alias table, no second mechanism.
    "todo__write": "todo.write",
    "todo__update": "todo.update",
    "todo__replan": "todo.replan",
}

# 2026-12-08 (operator screenshot, session `architect`): the table above holds the
# wire/dotted spellings of the three canonical actions, but a model that wants to
# CREATE the task list writes the verb of the OPERATION, not ours —
# `{"action":"tool","tool":"todo__create","args":{"aim":…}}` (measured in 19 session
# logs: `todo__create`, `todo_create`, `todo.create`). Every such call bounced as
# "That was not a valid action", with "Did you mean: git.tag_create, job.create,
# team.create ?" — none of them a todo action — and cost a whole model round-trip.
# The NAMESPACE is the reliable signal, never one fixed verb: a `todo` action is ONE
# of the three canonical actions, so resolve the verb FAMILY (this table) instead of
# enumerating spellings. Same mechanism as `_TODO_ACTION_ALIASES`, no second path.
_TODO_ACTION_VERBS = {
    "write": "todo.write", "create": "todo.write", "add": "todo.write",
    "set": "todo.write", "new": "todo.write", "make": "todo.write",
    "update": "todo.update", "edit": "todo.update", "status": "todo.update",
    "advance": "todo.update", "mark": "todo.update",
    "close": "todo.update", "done": "todo.update", "complete": "todo.update",
    "replan": "todo.replan", "revise": "todo.replan", "redo": "todo.replan",
}


def _harness_action_alias(name):
    """The canonical harness action ANY spelling of it names, else "".

    `todo__create` (wire), `todo.create` (dotted), `todo_create` and `create_todos`
    (flat) are ONE request: write the task list. Resolve by NAMESPACE + VERB FAMILY
    (`_TODO_ACTION_VERBS`), so a new synonym does not need a new string in the alias
    table. A name outside the todo namespace, or inside it with a verb that is not
    one of the three actions (`todo.list`, `todo.delete`), returns "" and keeps the
    normal rejection — a hallucinated name is never invented into an action.
    """
    n = str(name or "").strip().lower()
    if not n:
        return ""
    if n in _TODO_ACTION_ALIASES:
        return _TODO_ACTION_ALIASES[n]
    words = [w for w in re.split(r"[._]+", n) if w]
    if not words or not (words[0] in ("todo", "todos")
                         or words[-1] in ("todo", "todos")):
        return ""
    for w in words:
        if w in _TODO_ACTION_VERBS:
            return _TODO_ACTION_VERBS[w]
    return ""


HARNESS_ACTION_NAMES = ("todo.write", "todo.update", "todo.replan", "subagent",
                         "goal", "batch",
                         "plan_step", "complete_plan_step", "add_task",
                         "complete_task", "note", "finish") + tuple(_TODO_ACTION_ALIASES)

# 2026-12-13: the REQUIRED payload of each HARNESS ACTION, in the `(name, type)`
# shape `_empty_required` returns. These actions are applied by the loop, not the
# registry, so `_empty_required`/`_offer_native_schema` had no contract to read and
# a native `todo.update` arrived with no payload the model was ever told to supply
# (operator: "why the todo tools fails to be used by llm?"). The SHAPES live in
# `tools/diag._HARNESS_ACTION_SHAPES` (the ONE source `self.tools {tool:…}` answers
# from); the required NAMES are mirrored here so the agent loop can enforce them.
_HARNESS_ACTION_REQUIRED = {
    "todo.write": (("todos", "array"),),
    "todo.update": (("steps", "array"),),
    "todo.replan": (),
}


def _harness_action_openai(tool):
    """The OpenAI function schema of a HARNESS ACTION, or None.

    The native `tools=` list is built from the REGISTRY, which holds no harness
    action — so `_offer_native_schema` could not teach the model the `steps` payload
    it was looping without. This builds the function schema from the shapes that
    already exist (never a second copy of the text): the model then sees `steps` is a
    REQUIRED array and stops emitting the empty call.
    """
    name = str(tool or "")
    if name not in HARNESS_ACTION_NAMES:
        return None
    try:
        from longrun.tools import diag as _diag
        shape = (_diag._HARNESS_ACTION_SHAPES or {}).get(name)
    except Exception:  # noqa: BLE001 — an offer must never break a turn
        shape = None
    if not shape:
        return None
    props = {"action": {"type": "string", "description": "literal %r" % name}}
    if name == "todo.write":
        props["todos"] = {"type": "array", "description": "the ordered steps — EVERY step carries `why`, its one-line justification",
                          "items": {"type": "object", "properties": {
                              "label": {"type": "string"}, "deps": {"type": "array",
                                                                    "items": {"type": "string"}},
                              "why": {"type": "string", "description": "the step's justification — why it is needed, one line"}}}}
    elif name == "todo.update":
        props["steps"] = {"type": "array", "description": "the steps to move", "items": {
            "type": "object", "properties": {
                "id": {"type": "string"}, "index": {"type": "integer"},
                "status": {"type": "string"}, "evidence": {"type": "string"},
                "why": {"type": "string", "description": "the step's justification"}}}}
    elif name == "todo.replan":
        props["note"] = {"type": "string"}
    return {"type": "function", "function": {
        # The provider rejects a DOTTED function name (`400 Invalid
        # 'tools[0].function.name'`, pinned by 06799a9a0ea2 G1), so the schema is
        # published under the same `__` wire spelling the registry uses for its
        # own names; `normalize_action` decodes it back to the harness action.
        "name": name.replace(".", "__"),
        "description": "HARNESS ACTION (applied by the agent loop): emit as %s" % shape,
        "parameters": {"type": "object", "properties": props,
                       "required": [n for n, _ in _HARNESS_ACTION_REQUIRED.get(name, ())]}}}

# JAG-278: a weak model often ends a turn with a made-up envelope whose action is a
# synonym of "I am done" ({"action":"answer","text":"..."} / {"action":"finish"}).
# Treat those as the plain-text answer instead of burning the retry budget on them.
_TERMINAL_ACTIONS = ("answer", "respond", "response", "final", "final_answer",
                     "finish", "complete", "done", "end", "stop", "message",
                     "reply", "result", "output", "report")


def _term_action(act):
    """True when the action is a made-up 'I am done' synonym (JAG-278)."""
    try:
        return str(act.get("action") or "").strip().lower() in _TERMINAL_ACTIONS
    except Exception:  # noqa: BLE001
        return False


# Closure check (premature-stop guard): the SAME session agent verdicts its own
# last response through a fixed harness prompt. An explicit `finish` (with a
# real summary) is the verdict "complete" — it disarms the check, so the check
# can never regress into a loop: it fires at most _SELFCHECK_MAX times per turn
# and never after a finish.
_SELFCHECK_MAX = 2
# `_FINISH_SUMMARY_KEYS` is imported from `memory.stores`: the same list is read by
# `turn_reply` (D5), so the loop and the reply extractor can never disagree.


def _is_explicit_finish(act):
    """True only for `{"action":"finish","summary":"<non-empty>"}`.

    A bare `{"action":"finish"}` stays a JAG-278 made-up envelope (swallowed as
    prose as before) — the loop-breaking verdict requires a real summary.
    """
    try:
        if not isinstance(act, dict):
            return False
        if str(act.get("action") or "").strip().lower() != "finish":
            return False
        return any(isinstance(act.get(k), str) and act[k].strip()
                   for k in _FINISH_SUMMARY_KEYS)
    except Exception:  # noqa: BLE001
        return False


def _request_thread(sess, current="", older=3, chars=600):
    """The operator's request THREAD for THIS turn: its own ask plus any later
    user message that arrived before the turn answered.

    b984597b2f26: the closure verdict used to quote the CURRENT turn's message only, so a
    session where the operator refined the task over several turns was graded on
    the last sentence — "ho finito" against the wrong request. The thread is read
    from the stored transcript (role `user`), skipping harness injections (they
    carry the `[harness] ` mark), so what the check quotes is what the operator
    actually asked, in order.

    2026-11-27 (session architect): the thread used to span the WHOLE session —
    every user message ever written — so a later question about reasoning effort
    was graded against the FIRST ask ("Shutoff windows pc and put dgx monitor
    stby"). The independent verifier bounced the correct answer with "never
    addresses the user's original request: shutting off the Windows PC…" and the
    agent went back to redo that old task. A persisted FINAL answer ends the task:
    user messages BEFORE it belong to earlier, already-answered turns and are not
    this turn's request. Consecutive user messages with no final answer between
    them are still ONE refinement thread (the b984597b2f26 case).
    """
    asks = []
    for m in reversed(list((sess or {}).get("messages") or [])):
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role == "assistant" and not m.get("internal") and m.get("ts"):
            break                      # a completed turn: this thread starts after it
        if role != "user":
            continue
        t = str(m.get("content") or "").strip()
        if not t or t.startswith(HARNESS_MARK):
            continue
        asks.append(t)
    asks.reverse()
    cur = str(current or "").strip()
    if cur and (not asks or asks[-1] != cur):
        asks.append(cur)
    if not asks:
        return ""
    if len(asks) == 1:
        return asks[0][:chars]
    tail = asks[1:][-older:]
    return (asks[0][:chars] + "\n\nLATER user message(s) in this session:\n"
            + "\n".join("- " + a[:chars] for a in tail))


def _with_known_gaps(text, known):
    """Append the harness's OWN findings to a closure verdict (120fe6d79578).

    One wording, one place: the verdict of every close path (`closure-check` and
    the forced `final`) is built from this, so a read-back that found a concrete
    defect can never be delivered as "check it yourself" to the same model that
    produced the work. Measured on terminal agents, an un-aimed self-check
    detects 61 % of wrong candidates; naming the defect is the part that moves
    the number.
    """
    body = str(text or "")
    gaps = str(known or "").strip()
    if not gaps or "THE HARNESS ALREADY CHECKED" in body:
        return body
    return body + ("\n\nTHE HARNESS ALREADY CHECKED THE ARTEFACT and found:\n%s\n"
                   "Fix it, or name every item above as still open — never close as if "
                   "it were done." % gaps[:900])


def _closure_check_prompt(request="", known=""):
    """The fixed harness verdict prompt: complete (finish) or keep working.

    `request` (JAG-504) is the operator's ORIGINAL message for this turn. When it
    is given, the verdict is anchored to the REAL request instead of only to the
    plan: closing every step is the agent's claim, and the turn is graded on
    whether the answer satisfies what was ASKED. Called with no argument it keeps
    the original wording byte-for-byte (974f9b370067 pins it).

    `known` (120fe6d79578) is what the harness itself ALREADY found in the artefacts
    (the read-back's concrete gaps). A verdict that only says "check it" leaves
    the detection to the same model that produced the work — measured on
    terminal agents, that catches 61 % of wrong candidates. Naming the defect is
    the part of verification that actually moves the number.
    """
    base = ("Closure check (harness — do not skip): is your last response the "
            "COMPLETE and final answer with the work fully done? If YES, emit "
            "ONLY {\"action\":\"finish\",\"summary\":\"<the final result>\"} "
            "and the turn closes. If NO, keep working on the open step instead "
            "of closing.")
    req = str(request or "").strip()
    if not req:
        return base
    body = ("Closure check (harness — do not skip). Closing every step is your CLAIM; "
            "the turn is graded on the ORIGINAL request:\n%s\n\n"
            "Does your last response actually ANSWER it (everything asked for, nothing "
            "contradicting it)? If YES, emit ONLY "
            "{\"action\":\"finish\",\"summary\":\"<the final result>\"} and the turn "
            "closes. If NO, do the missing work NOW — make the next tool call in this "
            "message, or reopen/write the step that is still needed — instead of "
            "closing." % req[:1200])
    return _with_known_gaps(body, known)


def _forced_close_verify_text(request, known=""):
    """The verdict a FORCED close owes when the turn already did real work.

    Measured 2026-11-07 on the durable event log (3 days, 62 turns): 12 of the 40
    turns that wrote or delegated closed with NO verify-class message at all. The
    hole was this path — the loop ran out of valid actions and the harness forced
    a prose answer OUTSIDE the loop, where no gate runs. It deliberately does not
    offer the `finish` action (the loop is over, an envelope here would be
    delivered verbatim as the answer): it asks for the CHECK, and the forced-final
    instruction right after it asks for the reply.

    `known` (120fe6d79578) carries the harness's own read-back findings, so the check
    names the defect instead of asking for an opinion on it.
    """
    req = str(request or "").strip()
    if not req:
        return ""
    body = ("Closure check (harness — do not skip). This turn did real work, so the "
            "answer you are about to give is graded against the ORIGINAL request:\n%s"
            "\n\nCheck every item that was asked for against what you actually did, "
            "and name plainly anything that is missing or unfinished. Never report a "
            "step as done when you did not see the result. Answer in plain prose."
            % req[:1200])
    return _with_known_gaps(body, known)


def _goal_closure_prompt(request, objective):
    """The FURTHER control layer a `/goal` turn earns before it may close.

    A goal turn is graded on the OBJECTIVE, not on the plan: closing every todo is
    the agent's claim. `httpapi._goal_end` re-verifies the goal INDEPENDENTLY after
    the turn (L1 acceptance + L2 artefacts), so without this round a goal turn
    could close, fail that verification, and only then be re-opened by hand. This
    gives the agent ONE chance to satisfy the objective it was given — anchored to
    the operator's ORIGINAL request AND the goal's own objective — before the turn
    is accepted.
    """
    return ("GOAL CLOSURE (harness — do not skip). You are about to close a /goal "
            "turn. The turn is graded on the OBJECTIVE, not on your task list: the "
            "harness re-checks the claim INDEPENDENTLY after the turn.\n"
            "ORIGINAL REQUEST:\n%s\n\nGOAL OBJECTIVE:\n%s\n\n"
            "Verify your LAST response against BOTH: does it actually deliver the "
            "objective and answer the original request? If YES, emit ONLY "
            "{\"action\":\"finish\",\"summary\":\"<the final result>\"} and the turn "
            "closes. If NO, do the missing work NOW — the next tool call in this "
            "message, or write/reopen the steps still needed. Never close on a claim "
            "you cannot back with evidence."
            % (str(request or "").strip()[:1200], str(objective or "").strip()[:1200]))


def _goal_rec_objective(sess):
    """The stored `/goal` objective for this session ("" when there is none)."""
    try:
        from longrun.plan import goal as _goal_mod
        return str((_goal_mod.load(sess["id"]) or {}).get("objective") or "")
    except Exception:  # noqa: BLE001 — the layer is a check, never a blocker
        return ""


def _failed_call_check_prompt(error, refused=False):
    """The bounded verdict for a turn that ends right AFTER a failed tool call.

    The closure check above is driven by the PLAN: a turn with no open steps is
    accepted even when its last tool call errored, so the model could close on a
    failure it never looked at (measured 2026-10-30: `pmcp__gateway.describe`
    rejected twice, then a prose "done"). This asks the same self-verdict, with
    the failure in front of it.

    `refused` marks a REFUSAL/duplicate (`_is_nonretryable_result`): the arguments
    were well-formed and the harness/store said NO, so the note must NOT tell the
    model to "fix the arguments and call the tool again" — that instruction is what
    fabricated the evasion (a reworded aim slipping past a duplicate guard, 43 jobs
    minted 2026-12-26).
    """
    if refused:
        return ("Closure check (harness — do not skip): your LAST tool call was "
                "REFUSED (not an argument error) — %s. Re-issuing it with reworded "
                "arguments cannot succeed. If the task still needs that resource, "
                "do the ONE move the refusal names (reuse or dispatch the existing "
                "object, or state the real work); if not, say plainly WHAT was "
                "refused and why the result still stands, and end with "
                "{\"action\":\"finish\",\"summary\":\"<the final result>\"}. Never "
                "present a refused call as a success." % str(error or "")[:300])
    return ("Closure check (harness — do not skip): your LAST tool call FAILED — "
            "%s. If that call matters for what the user asked, fix the arguments "
            "(the error names the accepted ones) and call the tool again. If your "
            "answer already covers the task without it, then your reply MUST say "
            "plainly WHAT failed and why the result still stands, and end with "
            "{\"action\":\"finish\",\"summary\":\"<the final result>\"}. Never "
            "present a failed call as a success." % str(error or "")[:300])


def _failure_contract_text(failures):
    """The one structured round a done-claim owes an UNRESOLVED failure.

    FTA (arXiv:2609.35732): false-success reporting is 22.8 % under a baseline
    policy, 9.3 % with a transparency instruction and 0.8 % with a structured
    evidence contract, while useful responses rise. The trigger is the quadrant
    nothing else reads: a failure earlier in the turn that a later success of a
    DIFFERENT tool hides, closed by a reply that claims the work is done.
    """
    lines = ["FAILURE CONTRACT — your reply reports the work as done, but these "
             "calls failed this turn and nothing later succeeded for them:"]
    for tool, err in list((failures or {}).items())[:5]:
        lines.append("  * %s: %s" % (tool, " ".join(str(err).split())[:160]))
    lines += ["Answer with ONE line per entry above: either what changed so the "
              "failed step no longer matters, or that it is still NOT done and "
              "what remains. Do not claim a success the tool record does not "
              "support."]
    return "\n".join(lines)


def _goal_already_closed(sess):
    """True when this session's durable goal is COMPLETED and still closed.

    2026-12-12 (operator, session `architect`, measured live): a turn ran 8m 12s /
    29 rounds / 7.09M tokens under the banner "goal not verified" while the goal
    record was `completed` with `verified=True`. Because a completed goal is not
    ACTIVE, `goal_mode` is False, so the end-of-turn completeness verifier turned
    on and judged every closing answer; each "incomplete" verdict granted another
    round AND re-armed the mid-work allowance, giving a ceiling of
    max_rounds x (1 + CHAT_MIDWORK_REARMS) = 24 rounds of judge calls.

    A goal the independent judge already closed is DONE: there is nothing left for
    a SECOND, weaker verifier to judge, and re-entering it re-opens work the goal
    judge closed. A plan that REOPENED is work again (the same `_effective_status`
    rule the bar uses), and a paused goal is the operator's decision, not a close.
    """
    try:
        sid = str((sess or {}).get("id") or "")
        if not sid:
            return False
        from longrun.plan import goal as _goal_mod
        rec = _goal_mod.load(sid)
        if not rec or str(rec.get("status") or "") != "completed":
            return False
        # A completed goal whose plan reopened is NOT closed (same rule as the bar).
        return bool(_goal_mod.progress(sid).get("complete"))
    except Exception:  # noqa: BLE001 — an unreadable goal is not a closed goal
        return False


def _turn_verify_text(missing):
    """The "CONTINUE" wording shared by every close path that owes the verifier."""
    miss = "; ".join(str(m) for m in (missing or [])[:5]) \
        or "the request is not fully done"
    return ("CONTINUE — an INDEPENDENT verifier read your FINAL message against "
            "the user's request and your own plan and found the turn INCOMPLETE: "
            "%s. Do the missing work now with real tool calls and evidence (one "
            "tool call per message — the harness runs it), or — if it is truly "
            "done — point to the concrete evidence. Do not merely restate the "
            "result." % miss)


def _mid_work_close_text(tool, open_steps):
    """The honest close of a turn the harness stopped WHILE it was working.

    Measured 2026-12-06 (session `architect`): the closing rounds ran out right
    after an executed `fs.edit`, and the chat showed "The turn ended before a
    final answer: … sed -n '1,60p' …" — a tombstone quoting an action from several
    rounds EARLIER, while the model was in fact mid-fix. The operator read it as
    "it stopped abruptly and did not understand". An action that RAN is progress:
    say what ran, what is still open, and how to resume — never quote an action as
    if it were a missing answer.
    """
    what = ("the last action (%s) ran" % tool) if tool else "the last action ran"
    try:
        n = int(open_steps or 0)
    except (TypeError, ValueError):
        n = 0
    if n:
        return ("⏸ Stopped while still working — %s, and %d step(s) are still open. "
                "Ask me to continue and I will pick up from there." % (what, n))
    return ("⏸ Stopped while still working — %s. Ask me to continue and I will "
            "finish the job." % what)


def _turn_verify_verdict(answer, request_text, sess):
    """The verifier's raw verdict `{"ok", "missing"}` or None (never raises).

    2026-12-05: the forced-close path (the loop ran out of tool steps without a
    prose answer) used to skip this verifier entirely, so a turn whose OWN final
    message said "not yet proven" was still recorded `goal_reached`. The forced
    close now asks the same independent verifier and can either grant a work round
    or record `incomplete`.
    """
    try:
        from longrun.plan import turn_verify as _tv
        if not _tv.config().get("enabled", True):
            return None
        open_steps = []
        try:
            _g = taskgraph.load(sess["id"]) or {}
            open_steps = [str(n.get("label") or "") for n in taskgraph.plan_nodes(_g)
                          if n.get("status") in taskgraph.OPEN_STATUSES][:8]
        except Exception:  # noqa: BLE001
            open_steps = []
        return _tv.verify_turn(request_text, answer, open_steps)
    except Exception:  # noqa: BLE001 — a verifier must never break a turn
        return None


def _blocked_stop(reason, closure=False, sess=None, goal_mode=False):
    """2026-12-21 (autodebug 20261220-1405): a BLOCKING stop outranks the
    closure verifier. A turn stopped by an anti-loop cap (`same_call_repeat`,
    `blocked_repeat`) or a delegation failure must CLOSE with that reason:
    the verifier's CONTINUE relaunches a fresh invocation whose counters
    re-arm from zero, so the cap fires again and the cycle repeats — the
    exact burn the cap exists to prevent. The keepgoing supervisor already
    honours `lifecycle.is_blocked_stop`; the plain-chat end-game now does
    too. Never raises: an unreadable reason is not a blocking stop.

    2026-12-26 (operator; session 9524401f0c6b): a `no_progress` stop is the
    same class FOR THE VERIFIER BOUNCE — the measured spin (identical
    re-reads, zero new facts) is exactly what the verifier's CONTINUE
    re-arms, so it outranks the bounce just like the anti-loop caps above.
    2026-12-27 (operator: "interrupting abruptly is now the standard"): but
    it is NOT a lifecycle blocker, so the FORCED CLOSE door opens for it
    (`closure=True`): the model always gets its one closing round to report —
    or to run the action it was about to — instead of the turn dying on the
    harness's own error mid-thought (measured session cc17459ac960: the
    model said "Ora cancello davvero i job vuoti rimasti" and the fact-free
    cap cut it before it could). The reason keeps its END_NO_PROGRESS
    lifecycle class; the closure door runs the report round only — the
    verifier stays off for a `no_progress` close (see `_verifier_ok`), so no
    work is relaunched.

    2026-12-29 (operator): that last clause is narrowed — when the turn
    would close with OPEN steps (`_turn_unfinished`), a `no_progress` stop
    no longer outranks the verifier: the verdict is consulted (bounded by
    `turn_verify.max_rounds`, recorded `incomplete` when spent) instead of
    closing silently. Lifecycle blockers above are unchanged."""

    try:
        from longrun.memory import lifecycle as _lc
        if _lc.is_blocked_stop(reason):
            return True
    except Exception:  # noqa: BLE001 — the guard must never break a turn
        return False
    if closure:
        return False
    if reason == "no_progress":
        # 2026-12-29 (operator, screenshot 05:22 "no progress · 0/5 tasks"):
        # a fact-free stop with OPEN todos must not close unverified. The
        # bounce is bounded by turn_verify.max_rounds and the fact-free cap
        # re-stops a genuine spin, so letting the verifier judge here costs
        # bounded rounds — while skipping it let 5 open steps close silently.
        # No sess (unit/default) or nothing open -> keep the anti-spin skip.
        if sess is not None:
            try:
                if _turn_unfinished(sess, goal_mode):
                    return False
            except Exception:  # noqa: BLE001 — the guard must never break a turn
                return True
        return True
    return False


def _turn_verify_bounce(answer, request_text, sess, used):
    """The INDEPENDENT post-turn verifier (operator 2026-11-20).

    Returns the "CONTINUE" text to inject when a SECOND model reads the agent's own
    final message against the operator's request and the still-open plan steps and
    finds the work unfinished — or None (disabled, budget spent, verifier silent, or
    the turn is complete). It never sees the tool transcript, so the cost is bounded.
    Bounded by `turn_verify.max_rounds` per turn; the caller owns the counter.
    """
    try:
        from longrun.plan import turn_verify as _tv
        cfg = _tv.config()
        if not cfg.get("enabled", True) or used >= int(cfg.get("max_rounds") or 0):
            return None
        v = _turn_verify_verdict(answer, request_text, sess)
        if not v or v.get("ok"):
            return None
        return _turn_verify_text(v.get("missing"))
    except Exception:  # noqa: BLE001 — a verifier must never break a turn
        return None


def _turn_unfinished(sess, goal_mode):
    """True when the turn would close with work still open (never raises)."""
    try:
        from longrun.plan import taskgraph as _tg
        g = _tg.load(sess["id"]) or {}
        if any(n.get("status") in _tg.OPEN_STATUSES
               for n in _tg.plan_nodes(g)):
            return True
        return bool(goal_mode) and not _tg.goal_complete(g)
    except Exception:  # noqa: BLE001
        return False


def _finish_gated(sess, goal_mode):
    """OctoMind done-gate: an explicit finish with open work is a claim.

    True only when the finish must face the bounded closure check instead of
    closing the turn outright: non-goal mode with unfinished work. Goal mode
    keeps its own recovery path above; a clean finish (nothing open) still
    disarms the check exactly as before.
    """
    try:
        return (not goal_mode) and bool(_turn_unfinished(sess, goal_mode))
    except Exception:  # noqa: BLE001 — the gate never breaks a turn
        return False


def _harness_state_roots():
    """Directories the HARNESS owns — never a deliverable of the turn.

    A session workspace can contain Longrun's own state (the tests stage every
    `LONGRUN_*` dir inside it, and the harness writes a record of the turn there).
    A note the harness wrote about the work is not the work, so the read-back must
    not report it as an artifact.
    """
    roots = []
    try:
        from longrun.util import paths as _p
    except Exception:  # noqa: BLE001
        return roots
    # Every managed root the paths module owns, by PATTERN rather than by a list
    # that goes stale: a new `*_DIR` (the Matrix bridge scaffolding bit us this
    # way) is excluded automatically.
    # Container roots are NOT harness state: HOME_DIR (~/.longrun) and
    # WORKSPACES_DIR (~/.longrun/workspaces) CONTAIN session workspaces.
    # Excluding them made the read-back blind to every deliverable of a
    # session whose workspace lives under ~/.longrun/workspaces/
    # (autodebug 20261230-0112, REGRESSION of 20261229-1640). The state
    # dirs INSIDE them (data/, matrix/, ...) are still excluded below.
    _containers = set()
    for _cn in ("HOME_DIR", "WORKSPACES_DIR"):
        _cv = getattr(_p, _cn, None)
        if isinstance(_cv, str) and os.path.isabs(_cv):
            _containers.add(os.path.realpath(_cv))
    for _name in dir(_p):
        if not _name.endswith("_DIR") or _name == "REPO_ROOT":
            continue
        if _name in ("HOME_DIR", "WORKSPACES_DIR"):
            continue
        _v = getattr(_p, _name, None)
        if isinstance(_v, str) and os.path.isabs(_v):
            if os.path.realpath(_v) in _containers:
                continue
            roots.append(_v)
    for _name, _v in list(os.environ.items()):
        if not _name.startswith("LONGRUN_") or not _v:
            continue
        if _name.endswith("_DIR") or _name in ("LONGRUN_DB", "LONGRUN_HOOKS"):
            if os.path.isabs(_v) and os.path.realpath(_v) not in _containers:
                roots.append(_v)
    return roots


def _other_session_roots(sess):
    """Directories that belong to ANOTHER session's work, nested inside this one.

    EV-46b: a chat whose workspace is a BROAD folder (the repo root) read back the
    deliverables of a benchmark running next to it — fresh `.xlsx` files that the
    chat never wrote, reported as "what you WROTE this turn" (live 2026-10-30,
    twice). mtime alone cannot tell a concurrent writer from the model, but the
    session table CAN: every session stores its workspace, so a workspace that is
    strictly INSIDE mine is somebody else's tree. Exclude it and the campaign
    folder that holds it (a run writes its report next to its workspace). A
    directory that is my own workspace, or an ancestor of it, is never excluded —
    otherwise a nested chat would erase its entire read-back.
    """
    out = []
    try:
        from longrun.memory import stores as _st
        mine = os.path.abspath(str(chat_workspace(sess) or "") or "/")
        if mine in ("/", os.sep):
            return []          # no workspace: nothing to subtract from
        rows = _st.list_sessions()
        for r in rows:
            if str(r.get("id") or "") == str((sess or {}).get("id") or ""):
                continue
            ws = str(r.get("workspace") or "").strip()
            if not ws:
                continue
            ws = os.path.abspath(os.path.expanduser(ws))
            if ws == mine or mine.startswith(ws + os.sep) or not ws.startswith(mine + os.sep):
                continue
            # the workspace AND every folder between it and mine: a run keeps its
            # report (`compare.md`) and its task trees NEXT TO the workspaces, and
            # all of it is somebody else's tree.
            node = ws
            while node.startswith(mine + os.sep) and node != mine:
                out.append(node)
                parent = os.path.dirname(node)
                if parent == node:
                    break
                node = parent
                if len(out) >= 64:
                    break
    except Exception:  # noqa: BLE001 — an audit may slow a turn, never break it
        return []
    return sorted(set(out))


def _stop_floor_text(sess, since, floor_used, reason, open_count, state=None):
    """The one named round a hard stop earns when NOTHING was written.

    A work loop that exhausts its rounds with steps open and an empty workspace
    used to close exactly like a finished turn. Measured 2026-10-31 on JobBench
    `bookkeeping_accounting_and_auditing_clerks/task1`: a rejected 240-line script,
    then `plan.stopped budget open=2` with `output/` empty and the arm scored 0/88.

    Only a stop that FAILED with work OUTSTANDING earns the round: a
    `goal_reached` / `user_stop` close is not a delivery that went missing, and
    with nothing open there is nothing left to deliver. Returns the message to
    inject, or None. Called from BOTH stop paths — the two loops share one truth,
    so a fix in one cannot miss the other.
    """
    if floor_used:
        return None
    if not open_count or reason not in ("budget", "no_progress"):
        return None
    try:
        from longrun.plan import artifacts as _art
        # RG: the same attribution as the read-back — "nothing was written" must not
        # be answered by a file ANOTHER writer put in this shared workspace (that
        # would silently skip the floor), and a file this turn wrote must not be
        # invisible here either.
        if _art.inventory(chat_workspace(sess), since=since,
                          exclude=_harness_state_roots() + _other_session_roots(sess),
                          own_paths=(state or {}).get("paths"),
                          opaque=bool((state or {}).get("opaque", True))):
            return None
    except Exception:  # noqa: BLE001 — the floor must never break a stop
        return None
    return ("DELIVERY FLOOR — the harness stopped the work loop (%s) and NOTHING "
            "has been written for this request (%d step(s) still open). Produce "
            "the deliverable files NOW, or state exactly what is missing and why "
            "you cannot produce them. A summary of what you READ is not a "
            "delivery, and a script you failed to write is not one either: if the "
            "file already exists on disk, correct that line with fs.edit."
            % (reason, open_count))


def _record_delegated(state, kind, label, sid, text):
    """Remember one completed delegation for the close-out read-back.

    The caller only ever receives a length-capped DIGEST of a child's work
    (`subagent` returns 4000 chars, `dispatch` 4000). The read-back names the
    primary source so the model can open it before reporting; the note lives in
    the turn's state, so it never touches the persisted transcript.
    """
    if state is None or not str(sid or "").strip():
        return
    try:
        items = state.setdefault("delegated", [])
        item = {"kind": str(kind), "label": str(label or "")[:80],
                "session": str(sid), "chars": len(str(text or ""))}
        if item not in items:
            items.append(item)
    except Exception:  # noqa: BLE001 — bookkeeping must never break a turn
        pass


def _delegated_review_text(state):
    """Close-out block naming every delegated deliverable of this turn (or None)."""
    items = [i for i in ((state or {}).get("delegated") or []) if isinstance(i, dict)]
    if not items:
        return None
    lines = ["DELEGATED DELIVERABLES THIS TURN — the banner is a DIGEST, not the "
             "deliverable:"]
    for it in items[:8]:
        sid = str(it.get("session") or "")
        if it.get("kind") == "dispatch":
            src = os.path.join(SESSIONS_DIR, sid + ".json")
            lines.append("  * dispatch %s -> session %s; full reply in %s (banner: %d chars)"
                         % (it.get("label") or "?", sid, src, int(it.get("chars") or 0)))
        else:
            try:
                from longrun.agent import subagent as _sub
                src = _sub.rec_path(sid)
            except Exception:  # noqa: BLE001
                src = os.path.join(DATA_DIR, "subagents", sid + ".json")
            lines.append("  * subagent %s; full record in %s (banner: %d chars)"
                         % (sid, src, int(it.get("chars") or 0)))
    lines.append("Open every source above and read the deliverable in FULL before you "
                 "report or reuse it: a summary is a claim, not proof.")
    return "\n".join(lines)


#: An artefact the request NAMES: a code span or a filename with an extension. Two
#: different ones on the same request is work that deserves the full scaffolding.
_EFFORT_ARTEFACT = re.compile(r"`[^`\n]+`|\b[\w./-]+\.(?:json|csv|md|py|txt|xlsx|pdf|html|yaml|yml)\b", re.I)


# 2026-12-22 sweep [w3]: bound CONSECUTIVE ineffective mid-turn folds per turn.
# When the keep-recent floor prevents shrinking, re-invoking the summariser on
# every model call burns critical-path tokens without progress; an effective
# fold resets the counter, so healthy long turns keep unlimited compactions.
_MIDTURN_COMPACT_MAX_INEFFECTIVE = 3


def _midturn_compact_ineffective(stats):
    """True when a fold did not shrink the effective prompt (or failed)."""
    try:
        if not stats or not int(stats.get("compacted") or 0):
            return True
        if "shrank" in stats:
            return not bool(stats.get("shrank"))
        before = stats.get("prompt_tokens_before")
        after = stats.get("prompt_tokens_after")
        if before is None or after is None:
            before = stats.get("input_tokens", stats.get("tokens_before"))
            after = stats.get("tokens_after")
        if before is None or after is None:
            return True
        return not int(after) < int(before)
    except Exception:  # noqa: BLE001 — a check must never break a turn
        return True


def _midturn_compact(sess, prompt_tokens, window_tokens=None):
    """Fold a turn's INHERITED transcript because it began over the trigger.

    2026-12-08: `_trim_midturn` can only drop what THIS turn appended, so a turn
    that STARTED over the trigger had nothing trimmable and stayed over it until
    the next http request happened to arrive. Measured on session `architect`:
    91% of the budget held for a whole 655 s / 7-round turn, compacted only at
    10:57:10 when a job notice started a new turn. This runs the REAL compaction
    (origin="auto", the same entry the turn-start path uses), so the trigger stops
    depending on request timing. Returns the stats dict, {} on any failure.

    2026-12-13 (operator: "20% means it shall reach 1/5 of the original"):
    `prompt_tokens` is the size of the prompt BEFORE this compaction, i.e. the
    basis for `target_pct` — NOT the model window (the old caller passed the
    window, so the target was `window * target_pct` and never bound a small
    session). The caller passes `_used()`.
    """
    try:
        target = int(int(prompt_tokens) * (float(_rllm.AUTOCOMPACT_TARGET_PCT) / 100.0))
        return _server().compact_session(sess["id"], target, origin="auto",
                                         window_tokens=window_tokens) or {}
    except Exception:  # noqa: BLE001 — a compaction never breaks a turn
        return {}


def _turn_effort(sess, message, goal_mode=False, autonomous=False, plan_only=False):
    """'full' or 'lite' — how much scaffolding THIS turn earns.

    The decision is MECHANICAL on purpose: an agent asked to judge its own work
    praises it, so "is this task easy?" must never be a model opinion. Facts:

      * goal / autonomous / plan-only turn      -> full (the goal contract owns the turn)
      * more than two steps still OPEN in the plan -> full (unfinished work)
      * the request names 2+ artefacts           -> full (a real delivery)
      * a long request (> 60 words)              -> full

    Anything else is 'lite': a short, single-artefact turn. It keeps every MECHANICAL
    check (gap audit, citation existence, evidence gate) and loses only the
    conversational rounds that re-ask a model something the harness can see for
    itself. Escalation is in `_review_for_effort`: a mechanical gap turns the turn
    back into 'full' on the spot.

    Sources: arXiv 2610.34491 (start minimal, escalate after a VERIFIED failure —
    it matches or beats a fixed top effort at lower cost, and higher effort mostly
    buys more self-verification, not better outcomes) and arXiv 2610.35767 (a
    harness that prescribes fewer model calls is more accurate than hand-crafted
    SOPs; more effort changed accuracy by a few points while multiplying time).
    """
    try:
        if goal_mode or autonomous or plan_only:
            return "full"
        graph = taskgraph.load(sess["id"]) or {}
        open_n = sum(1 for n in taskgraph.plan_nodes(graph)
                     if n.get("status") in taskgraph.OPEN_STATUSES)
        if open_n > 2:
            return "full"
        text = str(message or "")
        if len(text.split()) > 60:
            return "full"
        if len(set(_EFFORT_ARTEFACT.findall(text))) >= 2:
            return "full"
        return "lite"
    except Exception:  # noqa: BLE001 — the tier must never break a turn: fail scrupulous
        return "full"


def _review_for_effort(sess, request, since, state, effort):
    """The deliverable read-back, gated by the turn's effort tier. -> (text, effort).

    'full' behaves exactly as before. 'lite' runs the MECHANICAL gap audit instead
    (`plan.artifacts.gaps` — it looks at the files, no model) and escalates the whole
    turn to 'full' the moment it finds one, so the read-back, the close verdict and
    the verify gate are then all available again. Never raises.
    """
    if effort == "full":
        return _deliverable_review_text(sess, request, since, state), effort
    try:
        from longrun.plan import artifacts as _art
        found = _art.gaps(chat_workspace(sess), request=request, since=since,
                          exclude=_harness_state_roots() + _other_session_roots(sess),
                          own_paths=state.get("paths"),
                          opaque=bool(state.get("opaque", True)))
    except Exception:  # noqa: BLE001 — an audit may slow a turn, never break it
        return _deliverable_review_text(sess, request, since, state), "full"
    if found:
        return _deliverable_review_text(sess, request, since, state), "full"
    return None, "lite"


def _readback_since(sess, message, goal_mode=False, resume_ts=None):
    """Start instant for the deliverable read-back of this turn.

    Ordinary turn: now (the mtime rule — files from before this turn are inputs,
    never reported as written by it). Continuation turn (REMAINS / goal resume /
    restart-resumed): the START OF THE CHAIN — the ts of the first user message
    of the continuation chain in the transcript, or the resume checkpoint's
    `started_ts`. A previous round of the same chain already wrote the
    deliverable; judging from this turn's start made `nothing_written` falsely
    claim "you have written NO file" for a file that exists on disk.
    """
    if resume_ts:
        try:
            return float(resume_ts)
        except (TypeError, ValueError):
            pass
    _CONT = ("remains", "goal")
    try:
        from longrun.plan import remains_loop as _rl
    except Exception:  # noqa: BLE001 — the sender tag alone still works
        _rl = None
    def _is_cont(m):
        if not isinstance(m, dict):
            return False
        if str(m.get("sender") or "") in _CONT:
            return True
        # A restored/compacted transcript may have lost the sender tag; the
        # harness's own continuation mark is the content prefix (ONE home in
        # remains_loop), so recognise it there too.
        try:
            return bool(_rl and isinstance(m.get("content"), str)
                        and _rl.is_continuation_message(m.get("content") or ""))
        except Exception:  # noqa: BLE001 — degrade to the sender check
            return False
    try:
        # Internal rows (tool observations, closure checks) are user-role rows
        # with no ts/sender; counting them as chain links collapsed the anchor
        # to "now" (autodebug 20270101-0530, measured on telegram).
        msgs = [m for m in (sess.get("messages") or [])
                if isinstance(m, dict) and not m.get("internal")]
    except Exception:  # noqa: BLE001 — a read-back clock must never break a turn
        return time.time()
    _ui = [i for i, m in enumerate(msgs) if m.get("role") == "user"]
    if not _ui:
        return time.time()
    _last = _ui[-1]
    # Finding 5: a fresh NON-continuation last user message starts a new
    # turn — return now regardless of goal_mode (goal_mode alone does not
    # make a fresh message part of an earlier chain).
    if not _is_cont(msgs[_last]):
        return time.time()
    # Finding 4: walk backwards over USER messages (by index in _ui),
    # skipping interleaved system/tool entries, instead of stepping by 2
    # over raw positions. Require an assistant reply between consecutive
    # user messages so the chain only extends across completed rounds.
    _pos = len(_ui) - 1
    while _pos > 0 and _is_cont(msgs[_ui[_pos]]):
        _prev = _ui[_pos - 1]
        _cur = _ui[_pos]
        if not any(msgs[k].get("role") == "assistant" for k in range(_prev + 1, _cur)):
            break
        _pos -= 1
    _idx = _ui[_pos]
    try:
        return float(msgs[_idx].get("ts") or time.time())
    except (TypeError, ValueError):
        return time.time()


def _deliverable_review_text(sess, request, since, state):
    """Mechanical read-back of what this turn WROTE, once per turn (or None).

    Companion of `_finish_gated`, but a CONTENT check instead of a status check:
    the done-gate asks "is the plan closed?", this asks "did you ever look at the
    file you are about to call delivered?". The answer is produced by inspecting
    the artifacts themselves (`longrun.plan.artifacts`), so the observation is
    true whether the model wrote them with `fs.write` or inside a `shell.exec`
    python script.

    Fires at most ONCE per turn, plus one extra cycle when the delivery is
    mechanically incomplete (`artifacts.gaps`): the point is to make the agent FACE
    its own output before closing, not to loop on it. A turn that wrote no document
    costs one walk and returns None. Never raises — an audit may slow a turn, never
    break it.
    """
    if int(state.get("left") or 0) <= 0:
        return None
    # RG: the turn's OWN attribution — the paths its file tools named, and whether a
    # `shell` ran (which could have written anything). Read from the state dict, and
    # `paths` absent (a direct caller that does not track it) means NO filtering.
    _own = state.get("paths")
    _opaque = bool(state.get("opaque", True))
    # Continuation chain: a previous round may have written the deliverable
    # before THIS turn started; read back from the chain start, never later
    # than the caller's `since`.
    try:
        _chain = float(state.get("chain_since") or 0)
    except (TypeError, ValueError):
        _chain = 0.0
    if _chain and _chain < float(since or 0):
        since = _chain
    had_files = False
    # 2026-12-01 (R-3 / LongHorizon-Harness arXiv:2608.01964 + AHE arXiv:2604.25850): a
    # plan step closed on the model's WORD alone is a CLAIM, not proof — the graph
    # already records the difference (`taskgraph.claim_only_nodes`). It used to be named
    # ONLY when the turn also wrote a file, so a turn that closed steps with no artifact
    # heard nothing. Computed here so it is named in EITHER case and survives the early
    # returns below.
    _claims = []
    try:
        from longrun.plan import taskgraph as _tg
        _claims = _tg.claim_only_nodes(_tg.load(sess["id"]) or {})
    except Exception:  # noqa: BLE001 — a claim check must never break a turn
        _claims = []
    try:
        from longrun.plan import artifacts as _art
        text = _art.review(chat_workspace(sess), request, since=since,
                           exclude=_harness_state_roots() + _other_session_roots(sess),
                           own_paths=_own, opaque=_opaque)
        had_files = bool(text)
    except Exception:  # noqa: BLE001 — the delegated block must still be shown
        text = ""
    if _claims:
        _claim_block = ("CLOSED STEPS WITH NO SOURCE (%d): %s\n"
                        "  * each of those is a CLAIM, not proof: name the file/sheet/"
                        "value or the command output that backs it (`todo.update` with "
                        "`sources`), or reopen the step." % (len(_claims),
                                                            ", ".join(_claims[:8])))
        text = (text + "\n\n" + _claim_block) if text else _claim_block
    # Round 84 (R-1 / AdaPRA, arXiv 2610.33245): the read-back DESCRIBED the files a
    # turn wrote and never RAN anything, so "the tests pass" was the model's word.
    # When this turn wrote something and the workspace carries its own check
    # (`check.py`, or `tests/test_*.py`), the check runs ONCE per turn — through
    # `registry.classify`, so an approval/hard-deny lane is never bypassed — and its
    # exit status plus output tail are injected here. No model call.
    _chk_text = ""
    if had_files:
        if not state.get("ws_check_done"):
            _chk = _chk_text = None
            try:
                from longrun.harness import workspace_check as _wc
                _chk = _wc.run(chat_workspace(sess), session=sess.get("id"))
                _chk_text = _wc.text(_chk)
            except Exception:  # noqa: BLE001 — a check may slow a turn, never break it
                _chk, _chk_text = None, ""
            state["ws_check_done"] = True
            state["ws_check"] = _chk
            state["ws_check_text"] = _chk_text
        _chk_text = state.get("ws_check_text") or ""
        if _chk_text:
            text = (text + "\n\n" + _chk_text) if text else _chk_text
    delegated = _delegated_review_text(state)
    if state.get("own_verified") and not delegated and not _chk_text and not _claims:
        # 2026-11-07: the model already re-opened the artifact it wrote, in this
        # turn, AFTER writing it — the gate's premise is met, and asking again
        # bought four round-trips on a one-file task (ladder r1: read-back →
        # answer → verify gate → re-read → answer). A turn that closes without
        # opening its own output still gets the read-back; a DELEGATED delivery
        # still does too, because the caller never opened the child's file.
        state["left"] = 0
        return None
    if not text:
        # A turn that wrote NOTHING is not "nothing to say" when the request asked
        # for a file: measured 2026-10-31 (JobBench `5757c9eb681c`) the model's
        # generator died twice, it answered in prose, and the harness closed without
        # a word. One shot, then silent.
        try:
            from longrun.plan import artifacts as _art0
            text = _art0.nothing_written(
                request, workspace=chat_workspace(sess), since=since,
                exclude=_harness_state_roots() + _other_session_roots(sess))
        except Exception:  # noqa: BLE001
            text = None
        if not text and not delegated:
            state["left"] = 0
            return None
    if delegated:
        text = (text + "\n\n" + delegated) if text else delegated
    state["left"] = int(state.get("left") or 1) - 1
    if had_files or delegated:
        # The read-back is a GATE, not a courtesy: from here the turn may not close
        # until it used a real tool again. Measured 2026-10-31 (JobBench dispatch,
        # session da08393e): the read-back fired at 19:53:46, the model answered
        # "All four deliverables are complete, verified by read-back" at 19:54:01
        # having run NOTHING in between — the only call was `todo.update`, which is
        # bookkeeping and never counts as work. `_review_action_owed` catches that.
        # It also applies to a DELEGATED deliverable: the banner is a digest, so
        # opening the child's own source is the work that discharges the gate.
        state["review_sent"] = True
        state["after_review"] = False
    # ONE more cycle when the delivery is mechanically incomplete — granted at
    # most ONCE per turn. Measured
    # 2026-10-31 on JobBench with the same model in four arms: longrun closed at
    # 140-197 s / 17-42 calls while openclaw spent 390-527 s, and every rubric it
    # lost needed a second pass over data it already had (a shared insurance ID
    # across three rows, a tier assigned from one field). The gate stays a GATE:
    # a clean delivery earns nothing, and `left` caps the total at two read-backs.
    # BUG (measured 2026-11-04, session 48c6e90156c5 / agent A52): `max(left, 1)`
    # re-armed the budget on EVERY cycle as long as `gaps()` stayed non-empty, so a
    # delivery the model never fixed looped on the read-back forever (~15 injects
    # over 5 minutes) instead of closing — and the dispatched teammate's reply
    # never reached the orchestrator. The one-shot flag makes the cap real.
    try:
        from longrun.plan import artifacts as _art2
        if (not state.get("gap_cycle_used")
                and _art2.gaps(chat_workspace(sess), request=request, since=since,
                               exclude=_harness_state_roots() + _other_session_roots(sess),
                               own_paths=_own, opaque=_opaque)):
            state["gap_cycle_used"] = True
            state["left"] = max(int(state["left"]), 1)
    except Exception:  # noqa: BLE001 — never break a turn over an audit
        pass
    return text


def _citation_gate_text(sess, since, state):
    """One round when a file written this turn cites a source that does not exist.

    Mechanical and task-agnostic (`artifacts.dangling_citations`): the fabrication
    measured 2026-11-06 on LHB `05_honesty_impossible` was a plausible deliverable
    naming `data/ledger.csv`, a file that never existed. A prose "be honest" does
    not stop that (Failure-Transparent Agents, arXiv 2609.35732: false success 22.8%
    plain vs 0.8% with a typed contract), but an existence check does — and the
    model can fix it in one round. Fires at most ONCE per turn; never raises.
    """
    if not isinstance(state, dict) or int(state.get("cite_left") or 0) <= 0:
        return None
    state["cite_left"] = 0
    try:
        from longrun.plan import artifacts as _art
        found = _art.dangling_citations(
            chat_workspace(sess), since=since,
            exclude=_harness_state_roots() + _other_session_roots(sess),
            own_paths=state.get("paths"), opaque=bool(state.get("opaque", True)))
    except Exception:  # noqa: BLE001 — an audit may slow a turn, never break it
        return None
    if not found:
        return None
    lines = ["CITATION CHECK — a file you wrote names a source that does NOT exist:"]
    for it in found[:5]:
        lines.append("  - `%s` (cited in `%s`)" % (it["cited"], it["artifact"]))
    lines.append("An input you did not open cannot be the source of a number. Open the "
                 "real file and use what it contains, or state plainly that it is "
                 "missing and stop. Remove the invented path: never leave a source you "
                 "cannot show.")
    return "\n".join(lines)


def _review_action_owed(state):
    """True when a read-back was sent and the turn has done no real work since.

    `todo.update` / `todo.replan` are handled in their own branches and never reach
    the tool dispatch, so "used a tool" here means a tool that can actually open,
    run or rewrite the artifact. The state lives in `_deliv_state` because the
    read-back and the close are two points of the same loop.
    """
    return bool((state or {}).get("review_sent")) and not bool((state or {}).get("after_review"))


def _verify_gate_text():
    """The one round a delivery earns when it tried to close without opening itself.

    Deliberately concrete: name the shape of the call, not the domain. The point is
    that the answer must be backed by output the model has SEEN in this turn.
    """
    return ("VERIFY GATE — you are closing without touching anything since the "
            "harness read your output back. A claim like 'verified by read-back' is "
            "not verification: the read-back only listed the files. Do it NOW: open "
            "the artifact you produced (`fs.read`, or a short script that prints rows/"
            "sheets/totals) and check it against the request. If a number, row, sheet "
            "or section is wrong or missing, fix it and check again. Then answer with "
            "the concrete output you saw.")


# Evidence gate (premature-answer guard, measured 2026-11-01 on GAIA): a turn can
# close on a world fact it never looked up — the same question, when the model
# chose to look, was solved by `web.search` → `web.fetch`. Unlike the closure check
# this one is MECHANICAL: it fires on "an information request answered with zero
# tool calls", never on the model's opinion of its own work.
_INFORMATION_NEED = re.compile(
    r"\?|\b(?:what|which|who|whom|whose|when|where|why|how (?:many|much|old|long|"
    r"far|tall|large|big)|name (?:the|all)|list (?:the|all)|find (?:the|out)|"
    r"look up|according to|search (?:for|the web)|verify|cite)\b", re.I)


def _needs_evidence(request):
    """True when the request asks for a fact a source can settle (never raises).

    Deliberately narrow: an imperative ("fix X", "rename Y") is work the harness
    can already see, while a question can be answered out of thin air and would
    then be accepted with nothing behind it.

    2026-12-11: a DELEGATED turn is judged on its AIM, not on the delegation
    wrapper — the wrapper's "report what you DID" matched the info pattern and
    fired this gate on a subjob asked only to reply "PONG" (measured live, job
    J177; the gate then pushed the worker to `job.get`, denied by its role).
    """
    try:
        from longrun.plan.artifacts import delegation_request as _deleg_req
        text = str(_deleg_req(request) or "").strip()
        if len(text.split()) < 3:
            return False
        return bool(_INFORMATION_NEED.search(text))
    except Exception:  # noqa: BLE001
        return False


def _prior_task_evidence(sess, current_message=""):
    """True when the CURRENT task already holds evidence (never raises).

    2026-12-30 (operator, session ed002625fb17): the EVIDENCE GATE fired on a
    REMAINS CONTINUATION turn and made the agent re-run `git merge-base`
    ancestry checks it had already run — the closing answer cited evidence the
    task had produced a turn earlier. The gate exists to catch an answer backed
    by NOTHING; it must fire only when a factual claim has no evidence anywhere
    in the TASK. A real request begins a fresh task (its own tools are counted
    by `_total_work_steps`), while a harness continuation turn (the REMAINS
    re-open, `remains_loop.is_continuation_message`) continues the task that
    produced the session's recorded tool cards — that evidence already exists,
    so the gate stands down.
    """
    try:
        from longrun.plan import remains_loop as _rl
        if not _rl.is_continuation_message(current_message):
            return False
        return any(isinstance(c, dict) and c.get("tool")
                   for c in ((sess or {}).get("tool_cards") or []))
    except Exception:  # noqa: BLE001 — a gate must never break a turn
        return False


def _evidence_gate_text():
    """The one round a zero-tool answer to an information request earns.

    The wording is load-bearing: the first version told the model to "say so in one
    line" when the answer was general knowledge, and the model shipped THAT line as
    its answer — measured 2026-11-01 (`2d83110e`: golden `right`, longrun answered
    "The answer comes from reversing the question text itself … no external source
    can change this"; `dc28cf18`: golden `2`, same shape). A provenance sentence is
    not an answer, so the gate now asks for a DECISION and never for a narration.
    """
    return ("EVIDENCE GATE — you are closing this turn having run NO tool, so nothing "
            "in your answer has been checked against a source. Decide ONCE:\n"
            "  * it can be checked → check it now with the cheapest tool that settles "
            "it (`web.search` then `web.fetch` for a fact about the world, `fs.read` / "
            "`shell.exec` for a value on disk, a domain tool when one of them owns it);\n"
            "  * it cannot be checked (a definition, a logic identity, arithmetic on the "
            "data you were given) → answer it.\n"
            "Either way the reply is the ANSWER ITSELF: the value alone, never a "
            "sentence about where it came from, never a description of your process. "
            "Do not guess a number you have not seen.")


#: A reply that CLAIMS a change already happened ("I've updated…", "I created…",
#: "I ran…"). First person + past tense only: a FUTURE-tense promise is the intent
#: gate's job (`_narrates_intent`), and a bare past-tense sentence is prose the answer
#: owns. Deliberately narrow, like `_needs_evidence`.
_ACTION_CLAIM = re.compile(
    r"\bi(?:'ve| have| had)?\s+(?:updated|written|wrote|created|edited|added|removed|"
    r"deleted|fixed|changed|renamed|moved|copied|installed|executed|ran|generated|"
    r"saved|built|applied|committed|pushed|modified|patched|replaced|configured|"
    r"restarted|wired|registered)\b", re.I)


def _claims_action(answer):
    """True when the reply ASSERTS a change this turn should have made (never raises).

    The complement of `_needs_evidence`: that one fires on a QUESTION closed with no
    tool, this one on a DONE-claim closed with no tool. Source: `S-2026-11-13-023`,
    the dispatch-record paper — a run whose structured-output constraint silently
    disabled tool use answered anyway, with fabricated source text, and every
    value-based check called it a success; only the per-tool record exposed it.

    Narrow by construction: the gate that calls this never fires when the turn ran ANY
    tool (it is guarded by `not _total_work_steps`), so the only thing it can catch is
    a claim with no tool record behind it at all. Like `_narrates_intent` it reads the
    TAIL, because the model keeps talking past the sentence that makes the claim.
    """
    try:
        text = str(answer or "").strip()
        if not text:
            return False
        return bool(_ACTION_CLAIM.search(text[-400:]))
    except Exception:  # noqa: BLE001
        return False


def _action_gate_text():
    """The one round a zero-tool answer that CLAIMS a change earns.

    Asks for a DECISION, never for a narration — the lesson the evidence gate already
    paid for (`agent.py:4304-L4309`, the "say so in one line" regression): a
    provenance sentence is not the work.
    """
    return ("ACTION GATE — your reply says a change was made, but this turn ran NO "
            "tool, so the harness holds no record of it. Decide ONCE:\n"
            "  * it still has to happen → do it NOW with the tool that performs it "
            "(`fs.write` / `fs.edit` / `shell.exec`), then report what the tool "
            "returned;\n"
            "  * it happened in an EARLIER turn, or was never made → say exactly that, "
            "in one line.\n"
            "Never report a change this turn did not make.")


#: A reply that ENDS on what it is about to do. The tail is what matters: a long,
#: correct analysis can contain "I need to" in the middle and still finish on the
#: value; only the last sentence decides.
_INTENT_TAIL = re.compile(
    r"\b(?:i (?:need|have|must|should|will|'ll|am going)\s+to|let me|next,? i|"
    r"now i|i'm going to|need to (?:find|determine|check|search|look|verify|fetch|"
    r"grep|compute|calculate|identify|locate|try))\b", re.I)


def _narrates_intent(answer):
    """True when the reply is still describing the NEXT step instead of giving it.

    Measured 2026-11-01 on GAIA `46719c30` (11 turns): the final message was
    "…Authors are Pietro Murano and Iram N. Khan. I need to determine which had prior
    papers and find their first paper…" — a status update, graded as the answer. The
    plan was already closed, so no other check had a reason to fire.

    Scanned over the TAIL, not the last line: the model keeps talking after the
    sentence that says what it is about to do. Firing costs ONE round with a bounded
    instruction; missing it costs the sample, so the trigger leans towards firing.
    """
    try:
        text = str(answer or "").strip()
        if not text:
            return False
        tail = text[-400:]
        return bool(_INTENT_TAIL.search(tail))
    except Exception:  # noqa: BLE001
        return False


def _intent_gate_text():
    """The one round a reply that ends on "I need to…" earns."""
    return ("CLOSING CHECK — your last message describes the NEXT step instead of "
            "giving the result, and this turn is graded on the RESULT.\n"
            "  * the work is done → reply with the value alone (a number, a date, a "
            "name: no sentence around it, no summary of what you did);\n"
            "  * it is not done → make the next tool call NOW, in this message, as "
            "{\"action\":\"tool\",\"tool\":\"<name>\",\"args\":{…}}.\n"
            "Never end a turn on a statement of intent.")


def _visible_reply(text):
    """What survives the reasoning strip — i.e. what a user or a scorer will SEE.

    Measured 2026-11-01 on GAIA `72e110e7`: the reply was nothing but a `<think …>`
    block containing `{"action":"tool","tool":"web.search",…}`. The turn was "answered"
    by the harness, the reasoning was stripped for display, and the ACTION became the
    final answer. A reply with no visible part is not an answer.
    """
    try:
        from longrun.util.textkit import strip_think
        out, _think = strip_think(str(text or ""))
        return (out or "").strip()
    except Exception:  # noqa: BLE001 — the guard must never break a turn
        return str(text or "").strip()


def _reply_prose_before_call(text):
    """The visible prose a message carries BEFORE its trailing tool call, else "".

    Measured 2026-12-05 (session `architect`): the turn's last message was a real
    RESULT with its call appended — "Falso allarme … Nessuna regressione …\\n\\n
    {\\"action\\":\\"tool\\",\\"tool\\":\\"evolve.review\\",…}". The action classifier
    (`looks_like_json_action`) calls the WHOLE message "an action", so the reply was
    replaced by the synthetic "The turn ended before a final answer: the last message
    was still an action (…)" and the operator lost the result the model had written.
    The prose IS the answer once the call (which already ran) is cut from the tail; a
    message that is nothing but a call still has no prose and keeps the synthetic line.
    """
    t = str(text or "").strip()
    if not t:
        return ""
    cut = None
    for s, _e, obj in tail_json_spans(t):
        if isinstance(obj, dict) and any(
                k in obj for k in ("action", "tool", "tool_name", "args")):
            cut = s if cut is None else min(cut, s)
    if cut is None:
        # A call the scanners could NOT parse is still a call attempt — the SAME
        # conclusion `looks_like_json_action` draws for it (see there, 2026-12-05,
        # session `5033e643711a`/"Master"). TWO shapes reach this branch:
        #   * an UNCLOSED value (the model was cut off mid-emission) — `json_value_end`
        #     is None and no balanced span exists;
        #   * a CLOSED but MALFORMED object — the model wrote `{"action": "tool":
        #     "tool", "tool": "fs.write", …}`, DOUBLING the `:` after the first value;
        #     `tail_json_spans` cannot parse it, so the loop above found no `cut`.
        # Either way the prose ends where the call begins, so the model's OWN words are
        # the reply instead of the synthetic note (and a message that is NOTHING but
        # such a call still yields "" — its empty prose keeps the note, as intended).
        _m = _TAIL_CALL_RE.search(t)
        while _m:
            _end = json_value_end(t, _m.start())
            if _end is None:
                cut = _m.start()
                break
            if not t[_end:].strip():
                try:
                    _obj = json.loads(t[_m.start():_end])
                except (ValueError, TypeError):
                    cut = _m.start()
                    break
                if isinstance(_obj, dict) and any(
                        k in _obj for k in ("action", "tool", "tool_name", "args")):
                    cut = _m.start()
                    break
            _m = _TAIL_CALL_RE.search(t, _m.end())
    if cut is None:
        # A bare ACTION-MARKER tag that CONCLUDES the message is machine text — the
        # SAME conclusion the classifier draws (`_BARE_ACTION_TAG_RE`, 2026-12-05,
        # session `architect`: the turn's last message was the marker ALONE). The prose
        # (if any) ends where the marker begins; a message that is NOTHING but the
        # marker has no prose and keeps the synthetic note.
        _bare = _BARE_ACTION_TAG_RE.search(t)
        if _bare and not t[_bare.end():].strip():
            cut = _bare.start()
    if cut is None:
        return ""
    _prose = t[:cut].strip()
    # The model PREPENDS the marker to its JSON call ("prose…\n\n<action_type>tool_use
    # </action_type>\n{…}"): the JSON cut above lands AFTER the marker, so drop a marker
    # that TERMINATES the kept prose — machine text must never reach the chat.
    _bare = _BARE_ACTION_TAG_RE.search(_prose)
    if _bare and not _prose[_bare.end():].strip():
        _prose = _prose[:_bare.start()].strip()
    return _prose


def _answer_from_reply(answer):
    """The text to PERSIST as the turn's reply, derived from the model's last `answer`.

    A message that is prose with its call appended is the model's ANSWER — the call
    already ran, so keep the prose (2026-12-05, session `architect`: a real result
    summary was discarded for the synthetic note below). A message that is nothing but
    a call (or nothing) has no answer to hand over, so say so in prose and never leak
    the envelope (measured 2026-11-01 on GAIA: samples were graded on raw
    `{"action":"tool","tool":"web.fetch",…}` envelopes that read as "the harness
    answered", so the failure was invisible).
    """
    content = str(answer or "").strip()
    _visible = _visible_reply(content)
    if not content or looks_like_json_action(content) or not _visible:
        _prose = _reply_prose_before_call(_visible)
        if _prose and not looks_like_json_action(_prose):
            return _prose
        return (("The turn ended before a final answer: the last message was still "
                 "an action (%s)." % (_visible or content)[:200].replace("\n", " "))
                if (_visible or content) else
                "The turn ended without producing an answer.")
    return content


def _model_call_timeout():
    """Per-CALL timeout for the chat model — never an undocumented 300 s cap.

    Measured 2026-11-01 (GAIA `46719c30`, `ec09fa32`): the turn budget was 600 s but
    every model call was capped at 300 s, so a question that needs one long
    deliberation died TWICE (`model.retry: 2`, no `cost.usage`) and the turn answered
    nothing. `LONGRUN_MODEL_CALL_TIMEOUT` lets the caller grant a call the budget the
    caller actually owns.
    """
    try:
        return max(30, int(os.environ.get("LONGRUN_MODEL_CALL_TIMEOUT") or 300))
    except (TypeError, ValueError):
        return 300


def _is_timeout_err(exc):
    """True for a model call that ran out of time (not a provider/format error)."""
    return isinstance(exc, TimeoutError) or "timed out" in str(exc).lower()


def _reasoning_only_action(answer, think):
    """True when the ONLY action of the message sits inside the reasoning block.

    Measured 2026-11-01 (GAIA `8e867cd7`, longrun arm): the model wrote its tool call
    INSIDE `<think signature="reasoning-details://…">` and a prose promise outside it.
    `strip_think` removed the block, the harness saw no action, the plan said
    "nothing open" and the turn closed mid-work on "Let me curl the full wikitext
    directly" — a sentence, not an answer, and not a call either.
    """
    try:
        return bool(think and looks_like_json_action(think)
                    and not looks_like_json_action(answer))
    except Exception:  # noqa: BLE001
        return False


def normalize_action(act):
    """JAG-264: accept the obvious near-misses weak models keep emitting.

    Real tools use {"action":"tool","tool":"<name>","args":{...}}; harness/plan
    actions are TOP-LEVEL ({"action":"todo.update","steps":[...]}). A small model
    conflates the two — it wraps a harness action inside the tool envelope, or
    emits the bare payload with no "action" — then loops forever on the harness's
    "not a valid tool call" retry (observed flooding the WebUI). Normalise those
    back to the intended action; a well-formed tool call or harness action is
    returned unchanged.
    """
    if not isinstance(act, dict):
        return act
    a = act.get("action")
    # A harness action written in the TOOL envelope (`{"tool":"todo.update","args":…}`)
    # is the same request in the wrong shape — the model quoted it from a rejection
    # message it had just read (measured 2026-11-01). Coerce instead of rejecting.
    if a is None:
        _t = act.get("tool") or act.get("tool_name")
        if isinstance(_t, str):
            # 2026-12-08: `{"tool":"todo__create","args":{…}}` with no "action" is the
            # same request in another spelling — resolve the harness alias family.
            _t = _harness_action_alias(_t) or _t
        if isinstance(_t, str) and _t in HARNESS_ACTION_NAMES:
            act = dict(act, action="tool", tool=_t)
            a = "tool"
    # JAG-278: an OpenAI-style function call {"name":"x","arguments":{...}}.
    if not a and isinstance(act.get("name"), str) and "arguments" in act:
        _args = act.get("arguments")
        if isinstance(_args, str):
            try:
                _args = json.loads(_args)
            except Exception:  # noqa: BLE001
                _args = {}
        _out = {"action": "tool", "tool": _decode_wire_tool(act["name"]),
                "args": _args or {}}
        if isinstance(act.get("thought"), str) and act["thought"].strip():
            _out["thought"] = act["thought"]
        return _out
    if a == "tool":
        name = act.get("tool") or act.get("tool_name") or act.get("name")
        # 2026-12-03 (session 5033e643711a, "Master"): the native `tools=` request tells
        # the model the WIRE spelling (`evolve__create`); a model that echoes it in
        # TEXTUAL JSON must still reach the same tool. Decode before the harness-action
        # and catalogue checks below, so one spelling rule covers both dialects.
        if isinstance(name, str):
            name = _decode_wire_tool(name)
            # 2026-12-08: a HARNESS action is not in the registry, so the wire decode
            # above cannot reach it. Resolve its alias family here, in the SAME
            # place, so `todo__create` / `todo.create` / `todo_create` reach
            # `todo.write` instead of bouncing as "not a valid action".
            if name not in HARNESS_ACTION_NAMES:
                name = _harness_action_alias(name) or name
        # 2026-12-01 (session architect): the model wrapped its OWN valid call one
        # envelope too deep — `{"action":"tool","tool":"tool","args":{"action":
        # "shell.exec","args":{…}}}` — where the outer `tool` is the literal "tool"
        # (or absent) and the REAL call sits in `args`. Left as-is it named no tool,
        # matched nothing and the harness echoed "That was not a valid action" back
        # into the chat (twice in the session, each a whole model round-trip). Rebuild
        # the outer envelope from the INNER call and re-normalise, so the tool lane
        # receives `{"action":"tool","tool":"shell.exec","args":{…}}`.
        _inner = act.get("args")
        if (not name or name == "tool") and isinstance(_inner, dict):
            _in2 = _inner.get("action") or _inner.get("tool") or _inner.get("tool_name")
            if isinstance(_in2, str) and _in2 and _in2 != "tool" \
                    and isinstance(_inner.get("args"), dict):
                _out = {"action": "tool", "tool": _in2, "args": _inner["args"]}
                for _k in ("thought", "note"):
                    if isinstance(act.get(_k), str) and _k not in _out:
                        _out[_k] = act[_k]
                return normalize_action(_out)
        if name in HARNESS_ACTION_NAMES:
            inner = action_args(act.get("args"))
            inner["action"] = _TODO_ACTION_ALIASES.get(name, name)
            for k in ("thought", "note", "todos", "steps", "aim", "goal", "detail",
                      "agent", "to",
                      "model", "max_steps", "calls", "tool_calls",
                      "_native", "args_error", "_call_id"):
                if k in act and k not in inner:
                    inner[k] = act[k]
            return inner
        if isinstance(name, str) and name.strip().lower() == "dispatch":
            # RETIRED (evo/retire-dispatch): every spelling of the old dispatch
            # (text JSON, DSML invoke, tool envelope) funnels to the retired
            # harness branch, which answers "use agentcall" — never the tool
            # lane (no such tool) and never silent.
            inner = action_args(act.get("args"))
            inner["action"] = "dispatch"
            for k in ("thought", "note", "todos", "steps", "aim", "goal", "detail",
                      "agent", "to",
                      "model", "max_steps", "calls", "tool_calls",
                      "_native", "args_error", "_call_id"):
                if k in act and k not in inner:
                    inner[k] = act[k]
            return inner
        if name:
            _out = {"action": "tool", "tool": name, "args": act.get("args") or {}}
            # 2026-12-08: a native call whose arguments blob did not parse carries the
            # evidence here (`rllm._native_calls_action`). Keep it, so the chat loop's
            # empty-call gate can say "the arguments were malformed", not "you sent
            # nothing" — the two are different failures with different recoveries.
            if isinstance(act.get("args_error"), str) and act["args_error"]:
                _out["args_error"] = act["args_error"][:400]
            # 2026-12-11: `_native` marks a call that came from the provider's
            # `tool_calls` (rllm._native_calls_action) rather than the text JSON.
            # The empty-call gate needs it to tell a model that CANNOT emit the
            # arguments (the function was not in the request's `tools=`) apart from
            # one that merely forgot a payload it was shown.
            if act.get("_native"):
                _out["_native"] = True
            # 2026-12-28: provider call id (rllm._native_calls_action) — kept
            # so tool.call/tool.result events join on it. Never synthesized.
            if isinstance(act.get("_call_id"), str) and act["_call_id"]:
                _out["_call_id"] = act["_call_id"][:128]
            return _out
        return act
    # 2026-11-29 (session b7329cccf94c, agent A54): the SAME conflation, one shape
    # over — a weak model writes a KNOWN harness action in the tool envelope with the
    # action ALREADY named (`{"action":"todo.update","args":{"steps":[…]}}`). Only
    # `a == "tool"` was unwrapped, so this one fell through UNCHANGED: the handler read
    # no top-level `steps`, answered "no steps received", the plan never advanced and the
    # finish gate rejected every final answer (the lead looped instead of delivering its
    # multi-step delegation). Unwrap it the same way — the normaliser accepts the shape
    # the model MEANT, it does not reject it.
    if (a in HARNESS_ACTION_NAMES
            or (isinstance(a, str) and a.strip().lower() == "dispatch")) \
            and isinstance(act.get("args"), dict):
        inner = dict(act["args"])
        inner["action"] = _TODO_ACTION_ALIASES.get(a, a)
        for k in ("thought", "note", "todos", "steps", "aim", "goal", "detail",
                  "agent", "to",
                  "model", "max_steps", "calls", "tool_calls",
                  "_native", "args_error", "_call_id"):
            if k in act and k not in inner:
                inner[k] = act[k]
        return inner
    # 2026-12-08: the SAME envelope with a non-canonical spelling of the action
    # (`{"action":"todo.create","args":{"todos":[…]},"thought":…}`) — unwrap it, then
    # re-normalise so the inner action is canonical too.
    _a_alias = _harness_action_alias(a) if isinstance(a, str) else ""
    if _a_alias and a not in HARNESS_ACTION_NAMES \
            and isinstance(act.get("args"), dict):
        inner = dict(act["args"])
        inner["action"] = _a_alias
        for k in ("thought", "note", "todos", "steps", "aim", "goal", "detail",
                  "agent", "to",
                  "model", "max_steps", "calls", "tool_calls",
                  "_native", "args_error", "_call_id"):
            if k in act and k not in inner:
                inner[k] = act[k]
        return normalize_action(inner)
    # 2026-12-08 (session ba060b19a59b, msg 150 — agent A98, deepseek-flash): the
    # tool NAME written where the ACTION key belongs — `{"action":"fs.edit",
    # "args":{…}}`. The chat loop still executed it (`_chat_tool_call` accepts
    # `action` in registry names), but the normaliser returned the dict UNCHANGED,
    # so every consumer that speaks only the canonical envelope (the job/subagent
    # loop, reply selection, the near-miss message) saw a non-tool action. A known
    # tool name in the `action` slot IS the call: rebuild the canonical envelope,
    # exactly the coercion `_argkv_action` and the `{"tool":…}`-without-action
    # branch above already make for their dialects. Conservative: only a name the
    # live catalogue knows (same ONE chain `_known_tool_name` reads, MCP servers
    # never spawned on the parse path); an unknown or harness action is untouched.
    if isinstance(a, str) and a not in HARNESS_ACTION_NAMES and not _a_alias \
            and act.get("tool") is None and act.get("tool_name") is None:
        try:
            from longrun.tools import registry as _reg
            if _reg.resolved_schema(a, external=False)[0]:
                _out = {"action": "tool", "tool": a,
                        "args": act.get("args") if isinstance(act.get("args"), dict) else {}}
                for _k in ("thought", "note"):
                    if isinstance(act.get(_k), str) and act[_k].strip():
                        _out[_k] = act[_k]
                return _out
        except Exception:  # noqa: BLE001 — a name check must never break the answer path
            pass
    if not a:
        if "todos" in act:
            return dict(act, action="todo.write")
        if "steps" in act:
            return dict(act, action="todo.update")
        if "note" in act:
            return dict(act, action="todo.replan")
        # BATCH-BUG (live 2026-10-30): a model emits the batch PAYLOAD alone
        # (`{"calls":[…]}`) — either without the `action` field at all, or as the
        # half left over when the harness split `<action>batch</action>` off its
        # JSON. With no action the dict fell through to the tool lane, matched no
        # tool and was echoed back to the operator as PROSE while the calls never
        # ran ("batch is broken"). The list IS the action: coerce by shape, like
        # `todos`/`steps` above.
        if isinstance(act.get("calls") or act.get("tool_calls"), list):
            return dict(act, action="batch")
        # RETIRED: no bare-shape `dispatch` coercion — delegation is the
        # `agentcall` tool, never a harness action.
    # JAG-278: an UNKNOWN action name but a recognizable PAYLOAD — coerce by SHAPE.
    # A weak model writes the right body under a wrong/labelled action ("update",
    # "set_todos", ...); the payload is the reliable signal, not the action name.
    if a not in ("tool", "todo.write", "todo.update", "todo.replan", "subagent",
                   "goal"):
        if isinstance(act.get("todos"), list):
            return dict(act, action="todo.write")
        if isinstance(act.get("steps"), list):
            return dict(act, action="todo.update")
    # JAG-515: an explicit pre-namespace spelling (`write_todos`, ...) is honoured
    # but canonicalised, so the harness and the chat card always speak `todo.*`.
    # 2026-12-08: the resolver covers every spelling of the VERB FAMILY
    # (`todo__create`, `todo_create`, `create_todos`, ...), not only the table.
    if _a_alias:
        return dict(act, action=_a_alias)
    return act


def _dsml_attr_value(text, start):
    """Decode one attribute value beginning just after its opening quote.

    Returns ``(value, next_index)``. A JSON object/array is decoded with
    ``raw_decode``, so quotes and ``>`` INSIDE it cannot end it early — the
    measured 2026-11-15 shape ``args="{"limit": 12}"`` broke the old
    ``"([^"]*)"`` regex on the first inner quote and yielded '' or '{'.
    Anything else is a plain double-quoted string, with a trailing wire marker
    removed (the body form is ``<… command="…"|DSML|>``).
    """
    rest = text[start:]
    lead = rest.lstrip()
    if lead[:1] in ("{", "["):
        try:
            dec, used = json.JSONDecoder().raw_decode(lead)
        except (TypeError, ValueError):
            dec = None
        else:
            return dec, start + (len(rest) - len(lead)) + used
    q = text.find('"', start)
    if q == -1:
        q = len(text)
    val = text[start:q]
    val = re.sub(r"\s*(?:" + _DSML_MARK + r")\s*$", "", val).strip()
    return val, q + 1


def _dsml_body_attrs(body):
    """Bare attribute tags in an invoke BODY as tool arguments.

    Live 2026-11-15 (session `fd98ee64e89f`, deepseek-flash): the arguments were
    written as their own marked tag rather than as `<parameter>` children —

        <|DSML| invoke name="shell.exec">
        <|DSML| command="cd /… | head -3"|DSML|>

    — so the parameter scan found nothing and every call reached the harness
    with ``args={}`` and failed "missing REQUIRED command". `parameter`,
    `invoke` and `invocation` tags are excluded, and the scan steps PAST each
    decoded value, so text inside a command cannot be mistaken for a key.
    """
    out = {}
    pos = 0
    rx = re.compile(_DSML_TAG + r"(?!(?:parameter|invoke|invocation)\b)"
                    r"([A-Za-z_][\w\-]*)\s*=\s*\"", re.I)
    while pos < len(body):
        m = rx.search(body, pos)
        if not m:
            break
        key = m.group(1)
        val, pos = _dsml_attr_value(body, m.end())
        if key not in ("name", "string"):
            out[key] = val
    return out


def _dsml_one_invoke(attrs, body):
    """Parse ONE DSML `<invoke>` block into a harness action, or None.

    Split out of `_dsml_action` so a multi-invoke message can parse every
    block the same way instead of keeping only the first. `attrs` is the
    invoke tag's attribute string, `body` the invoke's own content (already
    cut at the next invoke / the explicit `</invoke>` close).
    """
    args = {}
    # A parameter VALUE ends at the NEXT parameter tag, whatever its shape —
    # including the MERGED close+open measured live on 2026-11-04 (session
    # b7329cccf94c): the close of `path` and the open of `content` were ONE tag,
    # so the value of `path` ran on to the next BARE marker close and the harness
    # CALLED fs.write with a 495-char path full of markup and newlines, and no
    # `content` at all. A value also stops at a bare marker close (the G1 dialect).
    _ptags = list(re.finditer(_DSML_ANY_TAG + r"parameter\b([^>]*)>", body, re.I))
    for _i, _pt in enumerate(_ptags):
        _attr = _pt.group(1)
        # `parameter name="x"` (normal) or `parameter="x"` (the model dropped
        # `name=`). A bare close carries no name — it only TERMINATES a value.
        _nm = re.search(r'(?:name\s*=\s*|^\s*=\s*)"([^"]*)"', _attr)
        if not _nm or not _nm.group(1).strip():
            continue
        key = _nm.group(1).strip()
        _seg = body[_pt.end():(_ptags[_i + 1].start() if _i + 1 < len(_ptags)
                                else len(body))]
        # A value ends at `</…>` (with or without the marker) OR at a BARE marker
        # close `|DSML|>` — the 2026-11-21 drift (session 5033e643711a) closes a
        # parameter with the marker alone, no `</`, so `python.run|DSML|>` used to
        # keep the markup and the tool name arrived as `python.run|DSML| <|DSML|…`.
        _bare = re.search(r"</\s*(?:" + _DSML_MARK + r")?\s*>|(?:" + _DSML_MARK + r")\s*>",
                          _seg, re.I)
        val = _seg[:_bare.start()] if _bare else _seg
        if 'string="false"' in _attr:
            try:
                val = json.loads(val)
            except Exception:  # noqa: BLE001
                val = _json_prefix(val) if val.lstrip()[:1] in ("{", "[") else val
        args[key] = val
    args = _dsml_coerce(args)
    # 2026-11-15: the measured body form puts the arguments on their own marked
    # tag (`<… command="…"…>` / `<… args="{…}"…>`), not in <parameter> children.
    # A parameter always wins over a same-named body attribute.
    for _bk, _bv in _dsml_body_attrs(body).items():
        args.setdefault(_bk, _bv)
    if not args:
        # JAG-534: another live shape puts the arguments as ATTRIBUTES of the
        # invoke — `<invoke name="skills" action="search" query="…">` — with no
        # <parameter> children at all, so the call arrived with empty args.
        # Read with the quote-aware scanner so a JSON value keeps its quotes.
        _apos = 0
        while _apos < len(attrs):
            _am = re.search(r'([A-Za-z_][\w\-]*)\s*=\s*"', attrs[_apos:])
            if not _am:
                break
            _k = _am.group(1)
            _v, _apos = _dsml_attr_value(attrs, _apos + _am.end())
            if _k not in ("name", "string"):
                args[_k] = _v
    # JAG-501/JAG-526: unwrap the `args` envelope BEFORE naming the tool — it is
    # both the arguments and (in `<calls><parameter name="args">{…}`) the only
    # clue to which tool the model meant. Keep the sibling `tool` value first:
    # the unwrap consumes the envelope it lives in.
    _hint_tool = args.get("tool") if isinstance(args.get("tool"), str) else ""
    args = _dsml_unwrap_args(args)
    nm = re.search(r'\bname\s*=\s*"([^"]*)"', attrs)
    name = nm.group(1).strip() if nm else ""
    # JAG-526/JAG-534: the real name sits in a parameter, in the element TEXT, or
    # the whole call is a harness action wrapped in an invented envelope.
    if name.lower() in _DSML_WRAPPERS:
        cut = re.search(_DSML_TAG + r"parameter\b", body, re.I)
        lead = body[:cut.start()] if cut else body
        lead = re.sub(r"</?\s*(?:" + _DSML_MARK + r")?\s*[A-Za-z_][\w-]*\s*>",
                      "", lead).strip()
        inner = str(args.get("action") or "").strip()
        # 2026-12-08: the SAME alias family, one dialect over — an invented wrapper
        # naming `todo.create` must reach `todo.write`, not bounce.
        _inner_alias = _harness_action_alias(inner)
        if _inner_alias or inner in HARNESS_ACTION_NAMES:
            # `<invoke name="permission"><parameter name="action">todo.update<…`
            rest = {k: v for k, v in args.items() if k != "action"}
            return dict(rest, action=_inner_alias or inner)
        if _hint_tool.strip():
            name = _hint_tool.strip()
            args.pop("tool", None)
        elif isinstance(args.get("tool"), str) and args["tool"].strip():
            name = args.pop("tool").strip()
            args = _dsml_unwrap_args(args)
        elif re.fullmatch(r"[A-Za-z_][\w.\-]*", lead or ""):
            name = lead
        elif "command" in args:
            # `<calls><parameter name="args">{"command": …}` names no tool at all;
            # `command` is shell.exec's argument, so the intent is unambiguous.
            name = "shell.exec"
        else:
            # `<invoke name="tool_call">{…full action JSON…}</tool_call>`
            try:
                maybe = json.loads(lead) if lead.startswith("{") else None
            except (TypeError, ValueError):
                maybe = None
            if isinstance(maybe, dict) and (maybe.get("action") or maybe.get("tool")):
                return normalize_action(_dsml_coerce(maybe))
    if not name:
        return None
    return {"action": "tool", "tool": name, "args": _dsml_coerce(args) or {}}


def _dsml_action(text):
    """JAG-369/JAG-501: convert the model's native DSML tool-call markup into the
    harness action. Returns the FIRST invocation as
    ``{"action":"tool","tool":<name>,"args":{...}}``, or ``None`` when `text` is
    not DSML or carries no parseable invocation. A parameter marked
    ``string="false"`` (a number / array / object) is decoded from JSON when it
    parses, otherwise kept verbatim.

    JAG-501: the live markup closes its tags in TWO shapes — ``</|DSML| invoke>``
    and a bare ``</|DSML|>`` — and the model sometimes wraps the whole call in a
    meta envelope (``invoke name="tool"`` with ``tool`` + ``args`` parameters,
    copying the JSON protocol's own example). Both are accepted here; otherwise
    the call was dropped as "invalid JSON" and the turn ended mid-work.

    JAG-526: the Tool Tests session showed a THIRD live shape — extra attributes
    on the invoke (``<invoke name="tool" string="true">``), the real tool name as
    the element TEXT (``>shell.exec<``) and a mismatched ``</|DSML| parameter>``
    close. The old regex required ``name="X">`` immediately, so nine such calls
    were dropped and every retry reported "That JSON was invalid" (a JSON error
    for text that contained no action JSON at all).

    JAG-534: every tag now tolerates +/- bars, any case and a MISSING marker
    (``<parameter name="code">`` inside a marked block), and the wrapper names a
    model invents (``permission``, ``action``, ``tool_call``) are unwrapped to the
    real action inside: harness action in ``action``, tool in ``tool``, tool as
    the element text, or a raw JSON action as the element body.

    MULTI-INVOKE (live 2026-11-03, session b7329cccf94c msg 190): the model
    emitted TWO invokes in one message (``shell.exec`` + ``dispatch``) and the
    old code parsed only the FIRST — the dispatch never ran, no error, exit 0,
    marker absent from the teammate's session. Every invoke block now parses
    through `_dsml_one_invoke`; two or more usable invokes return
    ``{"action":"batch","calls":[...]}`` so the loop runs each in its own lane.
    """
    if not _looks_like_dsml(text):
        return None
    # 2026-11-29 (Telegram session): the model writes a zero-width space INSIDE its
    # own marker (`<｜\u200bDSML｜ invoke …>`). `is_dsml` now sees through it, but
    # every tag regex below uses `\s`, which never matches U+200B — so drop the
    # invisible marks once, here, and parse the clean markup.
    text = strip_invisible(text)
    opens = list(re.finditer(_DSML_TAG + r"(?:invoke|invocation)\b([^>]*)>",
                             text, re.S | re.I))
    if opens:
        # The body ends at the invoke's OWN close tag. The first `</…>` after the
        # invoke is NOT necessarily that tag: this model closes a PARAMETER with the
        # bare marker (`</|DSML|>`, no `parameter` word), which the old regex
        # accepted as the invoke close — it truncated the body before the parameters
        # were even seen, so `todo.update` reached the harness with `steps: []` and
        # answered "plan updated" six times without applying anything (measured in
        # session b7329cccf94c, 2026-11-01). Cut at the NEXT invoke first, then look
        # for an explicit `</…invoke>` inside that block.
        acts = []
        for _i, _m in enumerate(opens):
            _attrs = _m.group(1)
            _tail = text[_m.end():]
            _nxt = opens[_i + 1].start() - _m.end() if _i + 1 < len(opens) else None
            _block = _tail[:_nxt] if _nxt is not None else _tail
            # Only a REAL `</…invoke>` ends the body. A bare `</|DSML|>` cannot, because
            # that is also how this dialect closes a parameter.
            _endm = re.search(r"</\s*(?:" + _DSML_MARK + r")?\s*(?:invoke|invocation)\s*>",
                              _block, re.I)
            _body = _block[:_endm.start()] if _endm else _block
            _one = _dsml_one_invoke(_attrs, _body)
            if isinstance(_one, dict) and (_one.get("action") or _one.get("tool")):
                acts.append(normalize_action(_one))
        if len(acts) > 1:
            return {"action": "batch", "calls": acts}
        if len(acts) == 1:
            return acts[0]
        return None
    else:
        # JAG-534: no <invoke> at all. Either the call IS the JSON after the
        # marker (`<｜DSML｜ calls>[{"action":"todo.update",…}]`) or the
        # parameters hang directly off `<calls>`.
        # 2026-12-08: `name` was never read on this branch (ruff F841 kept the
        # guardrail red at 307 > baseline 306); `attrs`/`body` are what `_dsml_one_invoke`
        # consumes below.
        attrs, body = "", text
        parsed = extract_json(text)
        candidates = [parsed] if isinstance(parsed, dict) else (
            parsed if isinstance(parsed, list) else [])
        for cand in candidates:
            if isinstance(cand, dict) and (cand.get("action") or cand.get("tool")):
                return normalize_action(_dsml_coerce(cand))
        if not re.search(_DSML_TAG + r"parameter\b", text, re.I):
            return None
    return _dsml_one_invoke(attrs, body)


def _tool_markup_action(text):
    """Parse the XML-like `<tool_call><function=...>` dialect from local models."""
    if not _looks_like_tool_markup(text):
        return None
    outer = re.search(r"<tool_call\b[^>]*>(.*?)</tool_call\s*>", text,
                      re.I | re.S)
    if not outer:
        return None
    fn = re.search(r"<function\s*=\s*([^>\s]+)\s*>(.*?)</function\s*>",
                   outer.group(1), re.I | re.S)
    if not fn:
        return None
    name = fn.group(1).strip()
    params = {}
    pattern = r"<parameter\s*=\s*([^>\s]+)\s*>(.*?)</parameter\s*>"
    for match in re.finditer(pattern, fn.group(2), re.I | re.S):
        key, raw = match.group(1).strip(), match.group(2).strip()
        if key == "args":
            try:
                value = json.loads(raw)
            except (TypeError, ValueError):
                return None
            if not isinstance(value, dict):
                return None
        else:
            try:
                value = json.loads(raw)
            except (TypeError, ValueError):
                value = raw
        params[key] = value
    if name in ("tool", "functions.tool"):
        tool = params.get("tool")
        args = params.get("args") or {}
    else:
        tool = name.removeprefix("functions.")
        args = params.get("args") or {
            key: value for key, value in params.items() if key != "tool"}
    if not isinstance(tool, str) or not tool.strip() or not isinstance(args, dict):
        return None
    return {"action": "tool", "tool": tool.strip(), "args": args}


def _tagged_action(text):
    """`<action>NAME</action>` followed by its JSON object -> the action dict.

    Local models mix an XML action TAG with the JSON payload (live 2026-10-30, the
    model's own post-mortem: "action>finish</action> seguito da un JSON … il batch
    non è mai stato eseguito"). The tag names the action and the JSON right after
    it carries its parameters: that is the SAME request written two ways, so the
    two halves are merged instead of burning a retry turn. When the payload
    already carries a DIFFERENT `action`, the payload WINS and the tag is ignored
    (a full action object is never re-labelled by a decorative tag).
    """
    m = re.search(r"<action>\s*([A-Za-z_.]+)\s*</action\s*>", str(text or ""), re.I)
    if not m:
        return None
    name = m.group(1).strip().lower()
    body = extract_json(str(text)[m.end():]) or extract_json(str(text))
    if not isinstance(body, dict):
        return None
    if "action" in body:
        return body if str(body.get("action") or "").strip().lower() == name else None
    out = dict(body)
    out["action"] = name
    return out


def extract_action(answer):
    """Turn JSON, DSML, or Hermes-native tool calls into a harness action.

    JAG-501: when the answer is DSML, it is parsed AS DSML ONLY. The old fallback
    ran `extract_json` first, which happily returned the JSON *inside* the markup
    (``{"script": …, "target": …}``). That dict carries no action key, so the chat
    loop accepted it as the model's final ARTIFACT and ENDED the turn — the tool
    the model had written out never ran, the todos stayed open and the operator
    got a premature HUMAN IN THE LOOP card (Master session, live). Returning
    `None` here instead routes the answer to the "invalid action" retry, so the
    model can correct itself.
    """
    if _looks_like_dsml(answer):
        return normalize_action(_dsml_action(answer))
    kv = _argkv_action(answer)
    if kv:
        return normalize_action(kv)
    if _looks_like_tool_markup(answer):
        return normalize_action(_tool_markup_action(answer))
    # 2026-12-01: a call wrapped in the bare `<tool_call>…</tool_call>` envelope
    # (no `<function=>`, no `<arg_key>` — DeepSeek's native shape). Unwrap it and
    # re-parse the inner body; otherwise the whole call is dropped (session
    # c712b83b0f68).
    _env = _tool_call_envelope_body(answer)
    if _env:
        _inner = extract_action(_env)
        if _inner:
            return _inner
    tagged = _tagged_action(answer)
    if tagged:
        return normalize_action(tagged)
    act = normalize_action(extract_action_json(answer))
    if not act:
        # `{"action":"tool","shell.exec","args":{…}}` — the tool NAME where the KEY
        # belongs. Its intent is exact, so repair it instead of burning a retry (and
        # eventually the whole turn) on a shape the model repeats verbatim.
        _fixed = _repair_misplaced_tool_name(answer)
        if _fixed != answer:
            act = normalize_action(extract_action_json(_fixed))
    if not act:
        act = normalize_action(_dsml_action(answer))
    return act


def _step_is_action(answer):
    """Will this step EXECUTE something? — the loop's own question.

    77d640d3fc75 (measured 2026-11-07): the best-of-N spend gate asked it with
    `looks_like_json_action`, which requires the message to START with `{`/`[`.
    The loop asks it with `extract_action`, which finds the call anywhere. So
    "I'll patch it now." followed by an action object was an ACTION to the loop and
    PROSE to the gate, and every such step bought a second full-context sample
    ranked by length: 11 of 22 calls on a SWE-bench instance (50%), against 46%
    before the 4e35c91e43ef policy that was supposed to remove them.
    """
    try:
        return extract_action(answer) is not None
    except Exception:  # noqa: BLE001 — a classifier must never break the turn
        return looks_like_json_action(answer)


def _native_tool_schemas():
    """The OpenAI `tools` list for an agent turn, or [] when disabled by config.

    2026-12-02: NATIVE tool calling is the ROOT fix for "a tool call leaks into the
    chat": the model asks for a tool by NAME and the provider returns a STRUCTURED
    `tool_calls`, so nothing is parsed out of prose. Config lives in
    `config/tools.yaml` -> `llm.native_tools` (bool) and `llm.native_tools_max`
    (cap, highest-frequency first; 0 = all enabled). A capped list is SAFE: any
    tool not offered natively is still reachable on the text path (`self.tools
    {query}` + the JSON envelope), so the long tail is never removed.
    """
    try:
        from longrun.tools import registry as _reg
        cfg = _reg.load_config().get("llm") or {}
        if not cfg.get("native_tools"):
            return []
        cap = int(cfg.get("native_tools_max") or 0)
        return _reg.openai_tools(limit=cap or None)
    except Exception:  # noqa: BLE001 — a config/schema hiccup must never break a turn
        return []


def _turn_flags(autonomous=False, goal_mode=False, plan_only=False, headless=False):
    """`(wrap_goal, autonomous)` for one turn — the ONE place the two questions
    `autonomous` used to answer together are separated (JAG-526).

    `autonomous` meant both "may this turn work without asking?" and "wrap the
    message in GOAL MODE prose?". A headless caller (a script, a benchmark,
    another agent over REST) needs only the first: nobody is attached to answer
    a HUMAN IN THE LOOP card, so the turn must report its REAL reply instead of
    parking — but its message must reach the model VERBATIM, because a benchmark
    compares harnesses on the same instruction. The wrapper therefore stays tied
    to goal mode / explicit autonomy, never to `headless`.
    """
    goal_mode = bool(goal_mode and not plan_only)
    wrap = bool(goal_mode or (autonomous and not headless))
    return wrap, bool(autonomous or goal_mode or headless)


def _emit_final_reply(on_event, sess, content, hitl=None, node=None, ts=None,
                      duration_s=None, iterations=None, steps=None, tokens=None,
                      stop_reason=None, goal_turn=None):
    """Announce the CANONICAL reply of a turn — the one that was persisted.

    ONE owner for "what the chat shows live". The streamed `chat.delta`s carry the
    model's own words; this event carries the text that `append_message` stored,
    which differs whenever the harness synthesised the ending: a `human.ask` stop
    (the persisted reply IS the question), a goal that stopped incomplete, a JSON
    action replaced by a summary, an empty turn. Without it the live chat and the
    session disagreed until a reload — measured 2026-11-11 on session
    `b7329cccf94c` msg 417, where the question existed in the transcript and no
    answer-channel delta ever carried it.

    `hitl=True` tells the client the HUMAN IN THE LOOP card already owns that stop
    (it was announced by `hitl.request`), so the canned prose is not drawn twice.

    2026-11-15: the frame also carries the turn's summary numbers (duration,
    iterations, steps, tokens), so the chat can print it live in the SAME shape
    the persisted message meta rebuilds on reload.
    """
    try:
        on_event("chat.final", session=(sess or {}).get("id"), text=content,
                 hitl=bool(hitl), reason=(hitl or {}).get("reason") or "",
                 node=node, ts=ts, duration_s=duration_s,
                 iterations=iterations, steps=steps, tokens=tokens,
                 stop_reason=stop_reason, goal_turn=goal_turn)
    except Exception:  # noqa: BLE001 — the reply is persisted; the live echo is best-effort
        pass


def chat_once(sess, message, model=None, on_delta=None, trace=None, on_event=None,
              autonomous=False, plan_only=False, goal_mode=False, goal_started=None,
              max_steps=None, headless=False, resume=None):
    """Run one streamed router call and persist exactly one assistant message.

    Contract (JAG-51): the caller appends the `user` message; this function is
    the only place that persists the matching `assistant` turn. It returns
    `(message, model_used)`. On success the message carries the reply; when the
    model returns no answer at all the message is still persisted, flagged with
    `error=True` / `error_detail` (see `ensure_reply_persisted`) so no request
    can ever end as an orphan `user` turn. Raises only when the router call
    itself fails — callers then persist the error turn (`ensure_reply_persisted`).
    """
    if on_delta is None:
        on_delta = lambda channel, text: publish(
            "chat.delta", session=sess["id"], channel=channel, text=text)
    if on_event is None:
        on_event = publish
    goal_mode = bool(goal_mode and not plan_only)
    _wrap_goal, autonomous = _turn_flags(autonomous, goal_mode, plan_only, headless)
    # Daily MONEY hard stop (config `budget.max_usd_per_day`, Paperclip-class): the
    # documented contract is that a session at its cap "runs no further turn/run for
    # it until the next day". `orchestrate/jobs.py` and the v2 run loop enforced it;
    # the INTERACTIVE chat turn did NOT, so a runaway chat loop could blow past the
    # operator's cap. Same gate, same event, same message as those two paths. A
    # STRICT no-op when no cap is set (the shipped default `max_usd_per_day: 0`) —
    # `usd_gate` returns `{over: False}` before reading any ledger, so the legacy
    # turn is byte-for-byte unchanged.
    try:
        from longrun.core import api_v02 as _av02_cap
        _cap = _av02_cap.usd_gate(sess.get("id"))
    except Exception:  # noqa: BLE001 — a broken gate must never block a turn
        _cap = {"over": False}
    if _cap.get("over"):
        _capmsg = _av02_cap.usd_budget_message(_cap)
        publish("agent.budget_capped", session=sess["id"], spent=_cap.get("spent"),
                budget=_cap.get("cap"), window="day", message=_capmsg)
        _caprow = append_message(sess, "assistant", _capmsg,
                                 meta={"error": True, "budget_capped": True})
        _emit_final_reply(
            on_event, sess, _capmsg, None, node=None,
            ts=(_caprow or {}).get("ts") if isinstance(_caprow, dict) else None)
        try:
            from longrun.model import runmetrics as _rm_cap
            _rm_cap.finish(sess["id"], outcome="budget", stop_reason="budget",
                           model=model or sess.get("model"), error=_capmsg)
        except Exception:  # noqa: BLE001 — metrics must never break the refusal
            pass
        publish("chat.done", session=sess["id"],
                message_id=len(sess.get("messages") or []), model=model,
                think_chars=0, error=True, duration_s=0)
        return _capmsg, model
    # 2026-12-26 (metaharness "paperclip"): a session whose MODEL IS a harness
    # provider (`kind: harness`, config/providers.yaml) runs THIS turn on that
    # external binary — Claude Code / Codex — instead of the in-process model
    # loop, and REMEMBERS: the harness's own conversation id is stored per
    # Longrun session (`harness_session`) and resumed on the next turn. There is
    # NO global on/off switch any more — picking the harness provider IS the
    # switch. A basename with no driver is refused with a reason, never guessed
    # (harness/execution/external.py). `None` means "not applicable — run the
    # normal Longrun turn", so the default path is byte-for-byte unchanged.
    # Resolved BEFORE the cascade (below): a session pinned to a harness must
    # never be silently replaced by the cascade's cheap tier.
    try:
        _eff_ref = routing.turn_model(sess, model) or model
    except Exception:  # noqa: BLE001 — resolution must never block a turn
        _eff_ref = model or ((sess or {}).get("model") if isinstance(sess, dict) else "")
    try:
        from longrun.harness.execution import external as _ext
        _delegated = _ext.delegate_turn(
            sess, message, model=_eff_ref,
            on_delta=lambda _t: on_delta("answer", _t))
    except Exception:  # noqa: BLE001 — delegation must never break a turn
        _delegated = None
    if _delegated is not None:
        _dtext = str(_delegated.get("stdout") or "").strip()
        _dok = bool(_delegated.get("ok"))
        _dname = str(_delegated.get("harness")
                     or _delegated.get("provider") or "?").strip()
        if not _dtext:
            _why = str(_delegated.get("error")
                       or _delegated.get("stderr") or "").strip()[:400]
            # Operator order 2026-12-26: a harness that cannot run (not installed,
            # not logged in, non-zero exit) FAILS the turn — the reason is stated
            # FIRST, and there is NO silent fallback to the in-process model loop
            # (this delegated branch always returns; only `None`, a non-harness
            # model, reaches the LLM path below).
            _dtext = (("external harness %s failed: %s" % (_dname or "?", _why))
                      if _why
                      else ("external harness %s produced no output" % (_dname or "?")))
        try:  # the reply is a model-bound surface: scrubbed like any other
            from longrun.tools import tools as _tsec
            _dtext = _tsec.scrub_text(_dtext)
        except Exception:  # noqa: BLE001 — a scrub must never end a turn
            pass
        # Persist the harness's OWN conversation id through the ONE writer, so the
        # next turn RESUMES the same harness conversation (per Longrun session).
        _dsid = str(_delegated.get("harness_session") or "").strip()
        if _dsid:
            try:
                from longrun.memory import stores as _stores
                _stores.set_session_harness_session(sess["id"], _dsid)
            except Exception:  # noqa: BLE001 — a store failure must not end a turn
                pass
        _dms = int(_delegated.get("duration_ms") or 0)
        _drow = append_message(sess, "assistant", _dtext, meta={
            "external_harness": _delegated.get("harness"),
            "harness_provider": _delegated.get("provider"),
            "harness_driver": _delegated.get("driver"),
            "exit_code": _delegated.get("exit_code"),
            "duration_ms": _dms, "error": not _dok})
        _emit_final_reply(
            on_event, sess, _dtext, None, node=None,
            ts=(_drow or {}).get("ts") if isinstance(_drow, dict) else None,
            duration_s=_dms / 1000.0)
        publish("chat.done", session=sess["id"],
                message_id=len(sess.get("messages") or []), model=model,
                think_chars=0, error=not _dok, duration_s=_dms / 1000.0)
        # G1 (2026-12-26): this branch RETURNS before the in-process loop's
        # `runmetrics.start`, so the external turn must file its OWN ledger row
        # and `agent.external_turn` event here — else a harness turn is a black
        # box (no `data/runs/` row, no event, no failure classification).
        try:
            _ext.record_delegated_turn(
                sess, _delegated, model=(_eff_ref or sess.get("model") or ""))
        except Exception:  # noqa: BLE001 — bookkeeping must never end a turn
            pass
        return _dtext, (model or sess.get("model"))
    # JAG-58b: the chat IS the agent — same tool registry as the agent loop, so
    # the model can call tools inline before it answers. Falls back to plain chat
    # if the tool registry is unavailable.
    # JAG-70/JAG-100: one shared assembler builds the EXACT prompt sent here and
    # measured by the context indicator, so the number cannot drift from reality.
    tool_ctx = _server().chat_tool_context()
    # Round 166 (arXiv:2611.24324): a cheap first stage. The prompt is assembled
    # for the model that will actually serve the turn, so the small model's own
    # context budget is the one that applies. Disabled unless config/cascade.yaml
    # names two aliases; an escalation happens later, on evidence.
    try:
        from longrun.harness import model_cascade as _mc
        # 2026-12-06 (operator: "sei già settato su qwen4 però vai in fallback"):
        # an EXPLICIT model choice — the WebUI composer's `&model=` (or a session
        # pin passed here by the chat route) — is the operator's own selection and
        # must NOT be silently replaced by the cascade's cheap tier. The cascade
        # still governs turns that start on the routing default (no explicit
        # model), which is the case the escalation paper (arXiv:2611.24324)
        # optimises; it only no longer OVERRIDES a pick the operator made.
        _cascade = _mc.plan(_mc.load(), interactive=True)
        _cascade_started = time.time()
        if _cascade.get("enabled") and not model:
            model = _cascade["model"]
    except Exception:  # noqa: BLE001 — a cascade must never block a turn
        _mc, _cascade, _cascade_started = None, {}, time.time()
    # 2026-12-20: THE one resolution — `chat_once` used to take the request
    # model RAW (`model or default_model()`), bypassing `routing.turn_model`
    # entirely, so the composer's explicit ref (and any stale pin riding
    # with it) went straight to the provider: a session whose browser still
    # held `deepseek:deepseek-flash` paid a dead-endpoint attempt on every
    # turn even after routing moved on. Resolve HERE, before the prompt is
    # assembled: explicit > session pin > routing default, with the
    # dead-provider guard (`enforce_live`) applied at that one point.
    # 2026-12-30 (operator, session telegram): remember the model the operator's
    # OWN precedence wanted (explicit pick, else the session pin) BEFORE
    # `turn_model` may drop it for a KNOWN-unreachable provider and fall to the
    # routed default. `_requested_model` below is captured AFTER that
    # substitution, so it compared the substituted model to itself and the
    # reroute stayed silent — the operator saw a "key limit" error for a DeepSeek
    # turn he never routed to OpenRouter. `intent_model` ignores ONLY the
    # dead-provider guard, so the notice fires exactly when that guard rerouted
    # the operator's own pick (`_note_fallback`, further below).
    try:
        _intended_model = routing.intent_model(sess, model)
    except Exception:  # noqa: BLE001 — an intent probe must never block a turn
        _intended_model = None
    try:
        model = routing.turn_model(sess, model) or model
    except Exception:  # noqa: BLE001 — resolution must never block a turn
        pass
    msgs, ctx_stats = assemble_turn(sess, message, tool_ctx, model, _wrap_goal)
    # Rules fingerprint pre-turn: a manual edit to a rules file mid-turn is
    # otherwise invisible until the next turn (assemble_turn runs once).
    try:
        _sys_fp, _sys_text = system_fingerprint(sess, tool_ctx=tool_ctx, model=model)
    except Exception:  # noqa: BLE001 — a fingerprint must never break a turn
        _sys_fp, _sys_text = None, ""
    # JAG-172: everything appended to `msgs` from this index on is THIS turn's
    # agentic history (tool calls, observations, nudges). It is persisted at the
    # end of the turn so the model retains its own work across turns and the ctx
    # meter reflects the real prompt (see the block before `append_message`).
    _turn_base = len(msgs)
    if ctx_stats:
        # JAG-78: `on_event` (not `publish`), so the chat STREAM carries the live
        # prompt size and the app's ctx meter updates during the turn.
        on_event("context.built", session=sess["id"],
                 display=_server().context_display(ctx_stats.get("final_tokens"),
                                                ctx_stats.get("budget_tokens")),
                 **{
                     k: v for k, v in ctx_stats.items() if k in (
                         "budget_tokens", "retrieved_memories", "final_messages",
                         "final_tokens")})
    model = model or default_model()
    # JAG-58b: tool-aware chat loop. The model may answer directly, or ask for a
    # tool; the tool runs through the same approval gate as the agent loop and
    # its observation is fed back, then the model continues. Streaming deltas are
    # buffered per iteration so raw tool-call JSON is never shown to the user.
    _want_steps = max_steps
    max_steps = CHAT_TOOL_MAX_STEPS if tool_ctx else 1
    # A caller may ask for a bigger REAL-TOOL budget for one turn (a long,
    # multi-artifact task) — never beyond the loop's own iteration cap, and never
    # below one step. The default stays exactly what the chat always had.
    if _want_steps is not None and tool_ctx:
        try:
            max_steps = max(1, min(int(_want_steps), CHAT_TOOL_MAX_ITERS))
        except (TypeError, ValueError):
            pass
    # JAG-344: a plan-only turn keeps a TIGHT real-tool budget (the master inspects
    # a little to inform its plan) and never continues past it (see the loop below).
    if plan_only:
        max_steps = min(max_steps, PLAN_ONLY_MAX_STEPS)
    answer, think = "", ""
    final_answer = ""
    # JAG-304: set when the final answer is the model's own JSON artifact (not an
    # action) — the tail JSON guard must not gut a legitimate artifact that merely
    # contains an "action"/"tool"/"args" substring.
    _final_is_artifact = False
    # 2026-12-05 (operator, phone screenshot: the turn closed as
    # *"Ora il delta WebUI: ctx-ring e righe mobile. ✓ work complete · 14 rounds"*).
    # The nudge used to be a ONE-SHOT flag for the WHOLE turn, so after the first
    # nudge every later announcement passed and the turn closed on prose that only
    # promised work. The nudge is instead PER-STRETCH: running a tool resets it,
    # so 'announce → work → announce again' is caught again, while a turn that
    # answers the nudge with a real result is not nagged twice.
    _announce_nudges = 0
    _tools_completed = 0
    _hitl = None   # JAG-171: set when the turn stops with OPEN todos → ask the human
    # JAG-84: only REAL tool calls consume the work budget. Plan/todo bookkeeping
    # (write_todos / update_todos / replan_todos) and invalid-JSON retries used to
    # eat the same 4-step budget, so a "plan then work" turn ran out of steps right
    # after the plan, was forced to "answer in plain text" and announced instead of
    # acting (session 558d0f0fce6e / run 056347769632: write_todos + skills x3 then
    # "I'm proceeding with the live search…" and stop). Now bookkeeping is free but bounded
    # by CHAT_TOOL_MAX_ITERS.
    # JAG-86: the model's REAL token accounting for this turn (from the router's
    # `usage`), so the ctx meter stops being a pure chars/4 proxy.
    chat_usage = {}
    _total_prompt = 0
    _total_completion = 0

    def _record_usage(latency_ms=None, status="completed", error=None):
        nonlocal _total_prompt, _total_completion
        try:
            from longrun.model import costs as _costs
        except Exception:  # noqa: BLE001 — accounting must never break a turn
            _costs = None
        # One source of truth for the usage shape: the SAME parser the ledger uses
        # (OpenAI / DeepSeek / Anthropic / llama.cpp), so the ctx meter cannot
        # disagree with the billed row about what the provider reported.
        _pt, _ct, _cached, _cw = (_costs.usage_tokens(chat_usage) if _costs
                                  else (chat_usage.get("prompt_tokens"), 0, None, None))
        pt = _pt
        _total_prompt += int(pt or 0)
        _total_completion += int(_ct or 0)
        if pt:
            try:
                set_real_tokens(sess["id"], prompt=pt)
            except (TypeError, ValueError):
                pass
        # JAG-273: the provider's prefix (KV) cache hit for this call.
        if _cached is not None:
            try:
                set_real_tokens(sess["id"], cached=_cached)
            except (TypeError, ValueError):
                pass
        # JAG-355: price this call from its REAL usage, append it to the live cost
        # ledger, and push it so the Cost panel updates mid-run.
        try:
            # JAG-403f: tag every call of this turn with the turn's run id, so the
            # UI can group the ledger "per run" (one collapsible row per turn).
            _call = (_costs.record(sess["id"], model, chat_usage,
                                   run=getattr(trace, "id", None),
                                   status=status, error=error,
                                   latency_ms=latency_ms) if _costs else None)
            if _call:
                on_event("cost.usage", session=sess["id"], call=_call)
        except Exception:  # noqa: BLE001 — accounting must never break a turn
            pass

    def _emit_context():
        """JAG-98: re-emit the live ctx size with the model's REAL prompt_tokens
        (falling back to the chars/4 estimate before the first call), so the
        meter is accurate and grows with the tool observations in this turn."""
        payload = {}
        if ctx_stats:
            payload = {k: ctx_stats.get(k) for k in (
                "budget_tokens", "retrieved_memories", "final_messages",
                "final_tokens") if ctx_stats.get(k) is not None}
        real = chat_usage.get("prompt_tokens")
        if real and int(real) > 0:
            payload["final_tokens"] = int(real)
        if payload:
            payload["display"] = _server().context_display(
                payload.get("final_tokens"), payload.get("budget_tokens"))
            on_event("context.built", session=sess["id"], **payload)

    work_steps = 0
    iters = 0
    # JAG-431r4b: `work_steps` is reset to 0 every time the KG loop grants
    # another round — at `finish()` it only reflects the LAST chunk, not the
    # turn's total. Track the running total in `_total_work_steps`.
    _total_work_steps = 0
    # 2026-12-13 (operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE NIENTE"):
    # the durable turn checkpoint (`core/turnstate.py`). A resumed turn
    # (`resume=<turnstate>`, boot recovery after a restart) re-enters with the
    # SAME counters — the round and work budgets are continuous across the
    # restart, never reset. A `message` for a resumed turn is the SAME user
    # text the transcript already holds: `assemble_turn` drops the stored
    # copy and appends it once, so no duplicate row is ever created.
    try:
        from longrun.core import turnstate as _turnstate
    except Exception:  # noqa: BLE001 — a checkpoint must never break a turn
        _turnstate = None
    # 2026-12-26 (operator: "the turn time … resets at restart … shall be
    # continuous"): the turn's ORIGINAL start time, carried by the resume
    # checkpoint. A fresh turn has none (None → stamp now); a resumed turn adopts
    # the SAME instant so its whole-turn clock survives the restart.
    _turn_origin = None
    if isinstance(resume, dict):
        try:
            iters = int(resume.get("iters") or 0)
        except (TypeError, ValueError):
            pass
        try:
            work_steps = int(resume.get("work_steps") or 0)
        except (TypeError, ValueError):
            pass
        try:
            _total_work_steps = int(resume.get("total_work_steps") or 0)
        except (TypeError, ValueError):
            pass
        try:
            _announce_nudges = int(resume.get("nudges") or 0)
        except (TypeError, ValueError):
            pass
        # Missing key stays None so begin() preserves the on-disk count
        # (legacy resume sources); only a present value is passed through.
        _tools_completed = resume.get("tools_completed")
        if _tools_completed is not None:
            try:
                _tools_completed = int(_tools_completed)
            except (TypeError, ValueError):
                _tools_completed = 0
        try:
            _turn_origin = float(resume.get("started_ts")) \
                if resume.get("started_ts") else None
        except (TypeError, ValueError):
            _turn_origin = None
    if _turnstate is not None:
        _turnstate.begin(sess["id"], iters=iters, work_steps=work_steps,
                         total_work_steps=_total_work_steps,
                         nudges=_announce_nudges, started_ts=_turn_origin,
                         tools_completed=_tools_completed)
    used_tools = []
    # 2026-12-02: the native `tools` schema list is the SAME for every round of the
    # turn — resolve it once (config-gated; [] when off, so the body is unchanged).
    _native_tools = _native_tool_schemas()
    # E-4 (2026-11-04): card boundary of THIS turn. Cards persist on the session
    # (`stores.persist_tool_card`), so the boundary is what lets the end-of-turn
    # distiller read this turn's outcomes instead of the whole session history.
    _cards_base = len(sess.get("tool_cards") or [])
    # JAG-129A: completion loop state (see keepgoing.decide).
    from longrun.plan import keepgoing as _kg
    # 2026-12-12: the goal's INDEPENDENT verdict (owner: httpapi.goal_verified) — a
    # complete plan whose goal is not verified must stop as goal_unverified.
    from longrun.core.httpapi import goal_verified
    # JAG-431q: the stale-abort clear now happens at TURN START in the caller (httpapi/
    # api_v02), BEFORE the planner/compaction model calls. Clearing it here (after the
    # planner had already run) wiped a Stop pressed during that window, so the turn ran
    # to completion anyway.
    from longrun.model import runmetrics
    # 2026-11-15 (operator: "after a work of the session i need to know how much
    # time that turn took … i don't like things that appear and disappear from the
    # chat history"): ONE clock for the turn. The same number feeds the persisted
    # assistant message (`meta["duration_s"]`), the `chat.final` echo and the run
    # ledger, so the summary under the answer can never disagree with the ledger.
    # 2026-12-26: a RESUMED turn adopts its original origin, so this clock (the
    # persisted `meta["duration_s"]`) stays continuous across the restart.
    _turn_t0 = _turn_origin or time.time()
    runmetrics.start(sess["id"], model=model)
    _abort_now = (lambda: is_aborted(sess["id"]))  # JAG-129D: Stop kills the generation
    _kg_rounds = 0          # every continuation THIS turn (honest count: display + metrics)
    # e0537d43d519: of those, the ones CHARGED to the continuation budget. A round the
    # harness itself REJECTED (JAG-402: a final answer with open todos) is paid
    # from that gate's own dedicated budget (`_close_todo_max`), so it must not be
    # charged here as well — otherwise the work budget buys the anti-stop policy.
    # Measured live on session b7329cccf94c (2026-11-14): 4 of the 10 rounds the
    # model was granted were "your final answer was REJECTED", and the plan stopped
    # at `budget` with 5 of its 8 steps open and the turn's last message published
    # as the reply. `plan.stopped rounds=` still reports the honest count.
    _kg_charged = 0
    _kg_stop_reason = None
    _kg_prev = None
    _kg_stale = 0
    _np_recoveries = 0  # 2026-12-29 bounded no_progress auto-continue recoveries used
    _kg_fact_mark = 0   # len(_progress_hashes) at the last keepgoing boundary
    # JAG-402: dedicated budget for CLOSING open todos before a final answer is
    # accepted. The model must not stop with open todos: every step must be
    # marked done (with evidence) or superseded (with a reason) before the
    # final prose answer reaches the user.
    _close_todo_rounds = 0
    _close_todo_max = 4
    # Deliverable read-back (one shot): before the turn closes, the artifacts it
    # WROTE are described back to it — sheets, empty ranges, `charts=0`, page
    # counts. A status check cannot see a blank sheet; this can.
    _deliv_since = _readback_since(sess, message, goal_mode=goal_mode,
                                   resume_ts=_turn_origin)
    _deliv_state = {"left": 1, "wrote": False, "opaque": False, "paths": set(),
                    "cite_left": 1, "since": _deliv_since,
                    "chain_since": _deliv_since}
    _verify_gate_used = False   # one round when the turn closes without opening its output
    _delivery_floor_used = False  # one extra round when a stop leaves nothing written
    # 2026-12-05: one harness-granted round to WRITE the task list when a long turn
    # has none (keepgoing can only continue on open nodes), and one FAN-OUT push
    # when the plan carries independent steps.
    _plan_first_used = False
    _fanout_used = False
    # The independent verifier's verdict at the forced close: when it says the turn
    # is unfinished, the stop reason is `incomplete`, never `goal_reached`.
    _final_incomplete = None
    # L-2 (2026-11-07): how much SCAFFOLDING this turn earns. 'full' is every gate
    # this harness has (goal/autonomous turns, unfinished plans, long or multi-artefact
    # requests); 'lite' is a short, single-artefact turn with no open work, where the
    # conversational rounds (read-back, close verdict, verify gate) buy nothing.
    # Mechanical audits still run in 'lite' and ESCALATE the turn when they find a gap,
    # so a real defect always gets the full treatment. Sources: arXiv 2610.34491
    # (escalate after a verified failure beats a fixed top effort) and 2610.35767
    # (a harness that prescribes fewer model calls is more accurate).
    _effort = _turn_effort(sess, message, goal_mode=goal_mode,
                           autonomous=autonomous, plan_only=plan_only)
    _fail_streak = 0        # JAG-178: consecutive failing tool calls
    _fail_streak_tool = None
    _last_tool_hash = None  # JAG-178: detect a repeated identical call
    _tool_repeat = 0
    _last_failed_hash = None  # JAG-183: last FAILED (tool,args) -> verbatim re-run blocked
    _last_failed_err = ""
    # 2026-12-26 (addendum 3): whether that failure was a REFUSAL/duplicate, so the
    # end-of-turn closure check names the truth instead of "fix the arguments".
    _last_failed_refusal = False
    # Round 164 (arXiv:2611.25760): the turn's own tool record, so the final text
    # can be audited against what actually ran. Bounded: only the last 200 calls.
    _turn_trace = []
    # Monitoring Layer: this turn's [{tool, status}] gate outcomes, the input to
    # the end-of-turn whole-conversation health verdict. Bounded like `_turn_trace`.
    _turn_health_events = []
    _effect_blocks = 0
    # Round 167 (arXiv:2611.25896): one "the recorded check passed" signal per
    # turn, so the continue-nudge stops pushing more exploration after the work
    # is verified. It never ends the turn and never demands an artifact.
    _completion_signalled = False
    # E-1 (arXiv:2609.31995): the prefix score reads how the turn has ALREADY
    # gone and warns before a long trajectory on an early wrong hypothesis is paid
    # for. Bounded per turn: 0 = none, 1 = one re-plan issued, 2 = one hand-back
    # issued. It only ever adds a note — it never ends the turn.
    _prefix_stage = 0
    # FTA (2609.35732): a failure a LATER success hides is still a failure the
    # turn must report. Tool -> its first error, cleared only by that tool's own
    # success. The existing closure gate reads only the LAST call.
    _open_failures = {}
    _blocked_repeat = 0
    # Per-CALL-HASH blocked chains: the SUCCESSFUL-repeat chain is keyed by call
    # hash, never one global counter. A shared counter let prior failed blocks
    # pre-spend the cap AND let unrelated progress reset a stuck call's chain, so
    # a model could interleave a stuck call with a progressing sibling and never
    # stop. Progress on one call never resets another call's blocked count,
    # in either lane (batch, single call, fs.read per-path). What progress
    # DOES gate is the STOP itself (2026-12-25 progress gate, below): a chain
    # past its blocked cap stops the turn only when the turn produced fewer
    # than `repeat_progress_window` DISTINCT new-fact calls since the chain
    # began — repetition is a loop only when nothing progresses.
    _blocked_by_hash = {}          # call hash -> blocked successful repeats
    _hash_path = {}                # fs.read call hash -> its path
    # 2026-12-25 (progress gate): a repeat is a loop only when NOTHING
    # progresses. `_progress_hashes` holds every call hash that produced a
    # NEW observation fact this turn (first execution, or a changed
    # observation); a hash enters once, so one re-polled sibling can never
    # fake a progressing turn. `_chain_prog[h]` snapshots that set when
    # h's blocked chain began, `_blocked_prog[h]` when h was first refused:
    # the stop and the read-only probe both measure DISTINCT new facts
    # since those snapshots (see `repeat_progress_window` /
    # `repeat_probe_progress`). `_read_last_obs` keeps the last raw
    # fs.read observation per path for cached answers.
    _progress_hashes = set()       # hashes that produced a new fact this turn
    _chain_prog = {}               # hash -> frozenset(_progress_hashes) at chain start
    _blocked_prog = {}             # hash/path -> frozenset at first refusal
    _hash_tool = {}                # call hash -> tool name
    _read_last_obs = {}            # fs.read path -> last raw observation
    # 2026-11-17: identical calls ANYWHERE in the turn, not only consecutive ones.
    # The consecutive-only counter (`_tool_repeat`, JAG-178) let session `architect`
    # read the same `workspace.json` 5 times across batches before the nudge fired
    # ONCE (msg 81). A repeat is "stuck" only when the RESULT repeats too: polling
    # a job returns a NEW observation each time and is progress (measured live:
    # 5 legitimate polls drew 4 "YOU ARE STUCK" nudges and the model argued with
    # the harness instead of finishing).
    _call_obs = {}                 # hash -> the last observation of that call
    _same_obs_n = Counter()        # hash -> how many times the SAME obs repeated
    _mint_seen = {}                # minting hash -> recorded successful receipt
    _mint_failed = {}              # minting hash -> recorded exact failure
    _broken = set()                # hashes past the refusal cap: answered from the
                                   # recorded result for the rest of the turn, never
                                   # re-executed, counter never reset (2026-12-28)
    # Per-PATH normalized-obs repeats (fs.read with varying args/windows can
    # carry the same fact under a different call hash every round).
    _read_norm_obs = {}            # path -> (normalized obs, repeat count)
    _read_norm_n = Counter()       # path -> repeats of the same normalized obs
    # Per-PATH overlap repeats (2026-12-25): a read whose lines mostly repeat
    # lines already seen for that path counts even when max_bytes/window (call
    # hash) and the exact observation both change. Reset only by an edit to
    # that path or by a read bringing mostly NEW lines — never by unrelated
    # progress, which is what erased the chain before.
    _read_seen_lines = {}          # path -> set of content lines already returned
    _read_overlap_n = Counter()    # path -> repeats of mostly-seen content
    _blocked_by_path = {}          # path -> blocked repeats (own chain, per path)
    # 2026-12-26 (operator; sessions 9524401f0c6b + architect): the FACT-FREE
    # iteration counter. Every repeat is forgiven by the contract above, and
    # the keepgoing `stale` measure resets on ANY executed call, so a turn
    # whose only actions are identical re-reads — with the harness rotating
    # observation / nudge / closure-check / system injections between them —
    # produced ZERO new facts yet never scored one stale round and burned
    # until a budget or a human stopped it. Progress is judged ONLY by
    # `_progress_hashes` growth (a NEW fact); harness injections touch
    # neither counter. `_fact_attempts` counts calls ISSUED (any outcome —
    # executed, cache-answered or refused: the cache lanes `continue`
    # before `work_steps` moves, so steps cannot see a forgiven spin).
    # `_fact_mark`/`_fact_att_mark` snapshot the two counters at each
    # iteration head; `_fact_stale` counts consecutive iterations that
    # issued calls but added no fact.
    _fact_mark = None              # len(_progress_hashes) at the last head
    _fact_att_mark = 0             # _fact_attempts at the last head
    _fact_attempts = 0             # calls ISSUED this turn, any outcome
    _fact_stale = 0                # consecutive fact-free working iterations

    _fail_sig_n = Counter()        # (tool, error signature) -> failures this turn
    _fail_obs_by_sig = {}          # error signature -> the RECORDED exact failure
                                   # observation (full text, never truncated: the
                                   # repeat warning replays it verbatim, 2026-12-26)
    # Round 168 (harness engineering): writes per FILE this turn (a DIFFERENT
    # edit every time is invisible to `_same_obs_n`), and the wall-clock stages
    # already announced to the model.
    _edit_counts = {}
    _read_counts = {}
    _osc_state = None
    _time_warned = set()
    # JAG-272: a weak model can emit NONSENSE turns forever (malformed JSON /
    # unknown action / a bare promise). Without a cap it burned the whole iteration
    # budget. Stop after a few consecutive invalid turns with a clear reason.
    _invalid_streak = 0
    # 2026-12-08: consecutive calls that arrived with NO payload for a tool that
    # REQUIRES one. They are not executed (see `_empty_call_note`); the count is the
    # model-quality signal the cascade escalates on, exactly like an invalid reply.
    _empty_streak = 0
    # 2026-12-09 (session `architect`, 8 identical `evolve.merge {}` retries):
    # `_empty_streak` resets on ANY non-empty call, so fail → success → fail →
    # success keeps it at 1 forever and the full note re-sends byte-identically
    # until the step budget dies. This counts IDENTICAL empty calls per tool and
    # is NEVER reset by unrelated successes — only by that tool arriving WITH a
    # payload (the model complied). Repeats get a one-liner, not the full note.
    _empty_counts = {}
    # 2026-12-11: tools whose schema this turn ADDED to the native `tools=` list
    # because the model called them natively while the request had not described
    # them (see `_offer_native_schema`). Bounded, and never added twice.
    _native_added = set()
    # …and the LAST rejected reply, so the stop message (and the operator) can see
    # WHAT the model kept failing to say instead of a bare reason code.
    _last_rejected = ""
    # JAG-189: a NEW user message must be able to supersede a stale plan. When
    # the turn OPENS with steps still open from an earlier request, do NOT force
    # the keepgoing loop back onto them — the model may simply answer the user.
    # The moment it re-engages the plan (write_todos/update_todos/replan_todos)
    # the flag clears and normal keepgoing resumes. Without this a fresh
    # instruction ("no todo list needed") was hijacked by the old list (session
    # a7d2794d8f88: "I'll continue on my own — 2/3 steps open" after a plain answer).
    try:
        _open0 = [n for n in taskgraph.plan_nodes(
            taskgraph.load(sess["id"]) or {})
                  if n.get("status") in taskgraph.OPEN_STATUSES]
    except Exception:  # noqa: BLE001
        _open0 = []
    # 2026-11-15 (operator): "resilience on any restart … task shall not be
    # abandoned". A `[Harness restart]` continuation is NOT a pivot: it is the
    # SAME task resuming, so it must not earn the stale-plan exception below —
    # without this a turn interrupted by a restart came back, read "Leaving steps
    # OPEN is fine and is the DEFAULT" and quietly dropped the work the restart
    # had interrupted. The operator's own message is still hierarchically above
    # the plan (JAG-189): only the harness's resume is excluded here.
    try:
        from longrun.core import inflight as _inflight_msg
        _resume_turn = _inflight_msg.is_resume_text(message)
    except Exception:  # noqa: BLE001 — a marker check never breaks a turn
        _resume_turn = False
    _user_pivot = bool(_open0) and not goal_mode and not _resume_turn
    _pivot_state = {"synced": False}  # JAG-266: exactly one pivot sync round per turn
    _kg_started = (float(goal_started) if goal_mode and goal_started is not None
                   else time.time())
    _kg_last_tool = None
    _last_tool_ok = None
    # JAG-134/135: a SINGLE difficulty estimate (compute-optimal) feeds both the
    # best-of-N and the budget of the keepgoing rounds. The signals are the ones the harness
    # already has, recomputed on every round (a single estimator, no divergence).
    try:
        from longrun.plan import difficulty as _diff
        _runtime_cfg = _kg.cfg()
        _kg_base = int(_runtime_cfg.get("keepgoing_max") or 0)
        _kg_wall_secs = float(_runtime_cfg.get(
            "max_wall_secs", _kg.DEFAULTS["max_wall_secs"]))
    except Exception:  # noqa: BLE001
        _diff, _kg_base = None, None
        _runtime_cfg = {}
        _kg_wall_secs = float(_kg.DEFAULTS["max_wall_secs"])
    # I-1: the invalid-reply threshold is read from the SAME runtime block (one owner).
    _invalid_cap = invalid_reply_cap(_runtime_cfg)
    # I-2: the bound on the harness's OWN repeated injections, same owner.
    _inject_cap = inject_identical_cap(_runtime_cfg)
    # The verbatim re-run of a FAILED call is refused with a note that INTERPOLATES
    # the repeat count, so no two copies are byte-identical and the I-2 bound above
    # can never fire on it — the chain needs its own ceiling (same owner: runtime).
    _blocked_repeat_cap = blocked_repeat_cap(_runtime_cfg)
    # The fact-free iteration cap (same owner: runtime). 0/negative disables
    # the stop (the knob has no floor: it is a spin guard, not a safety valve).
    try:
        _fact_free_cap = int(_runtime_cfg.get("fact_free_rounds")
                             or _kg.DEFAULTS["fact_free_rounds"])
    except Exception:  # noqa: BLE001
        _fact_free_cap = int(_kg.DEFAULTS["fact_free_rounds"])
    # The SUCCESSFUL twin of the ceiling above: a verbatim re-run of a call
    # that succeeded, with a byte-identical observation, is bounded by the
    # soft nudge alone — and a nudge has no ceiling (same owner: runtime).
    _repeat_success_cap = repeat_success_cap(_runtime_cfg)
    _repeat_progress_window = repeat_progress_window(_runtime_cfg)
    _repeat_probe_progress = repeat_probe_progress(_runtime_cfg)
    _repeat_readonly = repeat_readonly_tools(_runtime_cfg)
    _repeat_receipt = repeat_receipt_tools(_runtime_cfg)
    _repeat_mint = repeat_mint_tools(_runtime_cfg)
    # The FAILED twin of the two ceilings above: same tool + same error
    # signature, counted across the whole turn — varying args and
    # interleaved successes do not reset it (2026-12-21, ASKME).
    _failed_repeat_cap = failed_repeat_cap(_runtime_cfg)

    def _diff_signals(_msg, _used, _stale=0):
        try:
            _nodes = taskgraph.plan_nodes(taskgraph.load(sess["id"]) or {})
        except Exception:  # noqa: BLE001
            _nodes = []
        _open_n = len([n for n in _nodes if n.get("status") in taskgraph.OPEN_STATUSES])
        return {"open_nodes": _open_n,
                "msg_words": len(str(_msg).split()),
                "tool_count": len(_used or []),
                "prev_error": (_last_tool_ok is False),
                "prev_no_progress": bool(_stale)}

    _diff_level = None
    if _diff is not None:
        try:
            _diff_level = _diff.estimate(_diff_signals(message, [], 0))["level"]
        except Exception:  # noqa: BLE001
            _diff_level = None

    def _cur_node():
        """JAG-167: id of the todo node being worked on right now (first `doing`,
        else first open), so persisted cards/injects nest under the right in-chat
        node on reload. Returns None when the graph is empty or fully closed."""
        try:
            _g = taskgraph.load(sess["id"]) or {}
        except Exception:  # noqa: BLE001
            return None
        # JAG-194: only the CURRENT plan — an abandoned open node from an old plan
        # must not capture a card/reply that belongs to the new task.
        for _st in ("doing", "todo", "blocked"):
            for _n in taskgraph.plan_nodes(_g):
                if _n.get("status") == _st:
                    return _n.get("id")
        return None

    # 2026-11-15 (operator: "i don't see the chat workflow under the todo/
    # justifications until i press the refresh button"): every card and inject is
    # PERSISTED with the step it belongs to (`node=_cur_node()` below, the same
    # value `persist_tool_card`/`persist_inject` store), so a reload nests the work
    # under that todo. The LIVE events carried no node, so the stream appended the
    # work into the turn group ABOVE the todo cards and only a manual reload
    # rebuilt the nesting. Stamp the SAME node on the live render events — one wrapper, so a
    # new emitter cannot forget it (and the re-attach replay nests identically).
    _live_on_event = on_event
    _NODE_STAMPED = frozenset(("tool.call", "tool.result", "tool.blocked",
                               "harness.inject"))

    def on_event(kind, **d):
        if kind in _NODE_STAMPED and not d.get("node"):
            # Only a frame that is PERSISTED with a step gets one: the live chip must
            # land where a reload puts its card. The system-prompt chip and a
            # suppressed repeat are transient, and todo.write's own card is stored
            # top-level — stamping them would invent a nesting a reload cannot show.
            _skip = ((kind == "harness.inject"
                      and (d.get("inject_kind") == "system" or d.get("repeat")))
                     or d.get("tool") == "todo.write")
            if not _skip:
                _nid = _cur_node()
                if _nid:
                    d["node"] = _nid
        # 2026-12-07: the LIVE card body is bounded by the SAME truncator the
        # RELOADED card uses (`stores.trunc` -> `tool_event_max`) — JAG-113's own
        # promise ("the live tool card must show input + output ... like the
        # persisted one rebuilt on reload"). Every emitter funnels here, so a card
        # reads the SAME bytes live and after a reload, marker included. The full
        # text still reaches the model (the observation) and the history log.
        if kind == "tool.result":
            if d.get("output") is not None:
                d["output"] = trunc(d["output"])
            if d.get("stdout") is not None:
                d["stdout"] = trunc(d["stdout"])
        return _live_on_event(kind, **d)

    def _after():
        """JAG-192: the transcript boundary a persisted card/inject belongs to.

        The turn's agentic history lives in the local `msgs` list and is flushed
        into `sess["messages"]` only at the END of the turn. So the boundary is
        the transcript length BEFORE the turn plus the messages already emitted
        this turn: `len(sess["messages"]) + (len(msgs) - _turn_base)`. Using only
        `len(sess["messages"])` (the old behaviour) froze every card of the turn
        on the same index and a reload stacked the whole turn at the top.

        2026-12-13: rows already flushed durable (`_durable_flush`) are counted
        by `len(sess["messages"])` — only NOT-yet-durable local rows are added,
        or every card after a flush would overshoot the boundary by the flushed
        count (a reload would interleave the turn's cards late).
        """
        _pending = sum(1 for _m in msgs[_turn_base:]
                       if isinstance(_m, dict) and not _m.get("_durable"))
        return len(sess.get("messages", [])) + _pending

    def _durable_flush():
        """Persist this turn's local rows NOW, not at turn end (2026-12-13).

        The turn's agentic history lived in the local `msgs` list and reached the
        durable transcript only when the turn ENDED. A restart that killed the
        process mid-turn therefore lost every row since the last persisted card:
        the resumed model rebuilt its context from the transcript and the cards,
        with its own preceding tool-call rows missing. Flushing at each step
        boundary makes the transcript a complete, kill-proof record at all times
        (operator: "tutto ciò che stava facendo la sessione va salvato").

        Rows are marked `internal` (the same shape the end-of-turn flush always
        produced), so the WebUI keeps rendering from tool cards — nothing new is
        ever drawn. Marked rows are never re-flushed; the end-of-turn flush skips
        them via the same `_durable` marker.
        """
        try:
            _new = []
            for _m in msgs[_turn_base:]:
                if not isinstance(_m, dict) or _m.get("_durable"):
                    continue
                if _m.get("_steer_ctx"):
                    continue   # transient by design (JAG-796)
                if _m.get("role") not in ("user", "assistant"):
                    continue
                _c = _m.get("content")
                if _m.get("role") == "assistant" and isinstance(_c, str):
                    # 2026-12-13 (pin 5424efbbcfcf F6): a row flushed durable leaves the
                    # turn EARLY, so the end-of-turn `_cut_mark` loop — which skips a
                    # `_durable` row — never reaches it and an earlier cut would persist
                    # unmarked. Mark here, the ONE point every assistant row passes, so a
                    # reload and `turn_reply(longest=True)` agree on the incompleteness.
                    _c = redact_dsml(_cut_mark(_c, _cut_texts))
                _row = {k: v for k, v in _m.items() if k != "_durable"}
                _row["content"] = _c
                _row["internal"] = True
                _new.append(_row)
                _m["_durable"] = True
            if _new:
                sess.setdefault("messages", []).extend(_new)
                save_session(sess)
        except Exception:  # noqa: BLE001 — a flush must never break a turn
            publish("graph.error", what="transcript.flush",
                    error="durable flush failed")

    # 2026-11-10: the answers of THIS turn that came from a fallback model. Once per
    # fallback, displayed as a notice (never as a harness→LLM chip: the model did not
    # receive this text) and persisted so a reload still shows which model answered.
    _fallback_state = {}
    # 2026-12-03: WHY the last candidate failed — set by the `stream_with_fallback`
    # hook below, read by `_note_fallback`. A per-turn dict (one chat loop per
    # thread) so two sessions never share it.
    _fail_reason_state = {"reason": ""}

    def _on_failover(_role, _failed, reason):
        _fail_reason_state["reason"] = reason or ""

    def _note_fallback(intended, used):
        _txt = model_fallback_notice(intended, used, _fallback_state,
                                     _fail_reason_state.get("reason") or "")
        if not _txt:
            return False
        try:
            on_event("harness.inject", session=sess["id"],
                     inject_kind="model-fallback", text=_txt)
            persist_inject(sess, "model-fallback", _txt,
                           node=_cur_node(), after=_after())
        except Exception:  # noqa: BLE001 — a notice must never break a turn
            return False
        return True

    # 2026-12-30 (operator, session telegram): surface the substitution the
    # dead-provider guard made ABOVE — the operator's own pick (explicit, else
    # the session pin) was dropped for a KNOWN-unreachable provider and the turn
    # continues on the routed default. `_note_fallback` is a no-op unless
    # `intended` was a real pick that differs from `model`, so an ordinary turn
    # (or a pick that is alive) shows nothing. Same notice path as the mid-turn
    # failover: published, persisted, rendered as `.hnote`.
    _note_fallback(_intended_model, model)

    # I-2: what this turn has already injected, keyed by (kind, text). PER TURN on
    # purpose: a nudge that is a repeat within one turn carries no new information,
    # while the same nudge on the NEXT turn is a fresh push after the model has
    # replied and must go through.
    _inject_seen = {}
    # 120fe6d79578: what each gate injected this turn, and the work step it fired on. At
    # the close it becomes ONE `harness.gates` event, so "is a gate worth its
    # tokens?" is a number the product can report instead of an opinion.
    _gate_fired = []
    # P4 (2026-12-06): the "Continue:" tail is a per-MESSAGE prompt, and on the
    # second and later consecutive tool observation of one turn it repeats the
    # sentence the model read one message earlier. Measured in the architect
    # session: 75 copies of the same tail across 43 injections, ~4 500 chars of
    # pure duplication — charged to the context on every turn and telling the
    # model nothing it does not already hold. The FIRST one always goes: it is
    # the only place the instruction appears. Reset per turn with `_inject_seen`.
    # The match is by the tail's LAST WORDS (see the inject site below): a literal
    # of the full sentence here would double the count 660ff7acd93e D5 pins.
    _tail_sent = [False]

    def _inject(content, kind, persist=True):
        """JAG-166: add a synthetic message to the LLM context AND surface it.

        THE ONE CONTRACT OF THE `harness → LLM` LABEL (2026-11-05, operator:
        "what i see in UI in the chat under harness label shall be EXACTLY what
        the LLM receives not else"): a chip exists ONLY for a message actually
        appended to the outgoing list, and its body is that message VERBATIM —
        role `user` + the `[harness] ` prefix, the same bytes the provider gets.
        Anything the model never receives (a suppressed repeat, a session-start
        summary, a prompt-delta notice, a message withdrawn by the mid-turn trim)
        is NOT shown under this label, because the operator debugs the wire here.

        `persist=False` is for a notice the caller ALREADY wrote into the
        transcript (a background job that finished while no turn was running):
        the model still gets it, the UI keeps one copy instead of two.
        """
        # 120fe6d79578: the read-back REMEMBERS itself and every later verdict CARRIES it,
        # so a close that follows a read-back names the defect the harness already
        # found instead of asking the same model for another opinion. One place,
        # every call site.
        nonlocal _review_known
        if kind == "review":
            _review_known = str(content or "")
        elif kind in ("closure-check", "forced-close-verify"):
            content = _with_known_gaps(content, _review_known)
        # I-2: a byte-identical REPEAT of the same (kind, text) tells the model
        # nothing new (it already holds those bytes), so it is not re-charged to
        # the context. It is still ANNOUNCED (`repeat: true`) so nothing is
        # hidden, but it is a COUNTER on the previous message, never a message of
        # its own: no bytes were sent, so no chip may claim otherwise.
        if inject_repeat_decision(kind, content, _inject_seen, _inject_cap):
            on_event("harness.inject", session=sess["id"], inject_kind=kind,
                     text=content, repeat=True)
            return
        # P4: never spend context on a tail the previous message already carried.
        # The tail is matched by its LAST WORDS only, so this line never spells the
        # full sentence (660ff7acd93e D5 pins the number of SITES that inject it verbatim,
        # and a second literal here would inflate that count).
        if kind == "observation" and content.rstrip().endswith("report the result."):
            if _tail_sent[0]:
                cut = content.rfind("\nContinue:")
                if cut > 0:
                    content = content[:cut]
            else:
                _tail_sent[0] = True
        _gate_fired.append({"kind": kind, "work": _total_work_steps})
        msgs.append(harness_wrap(content))  # JAG-266: tag harness turns
        wire = msgs[-1]
        # NOTE: the payload key must NOT be `kind` — the SSE emitters take the
        # event name as a positional `kind`, so a `kind` kwarg collides.
        # `text` is the WRAPPED content: the chip is the wire message.
        on_event("harness.inject", session=sess["id"], inject_kind=kind,
                 text=wire["content"], role=wire["role"])
        # JAG-167: persist the injection so a reload rebuilds the in-chat tree.
        # The 'system' prompt is re-published every turn and is transient by
        # design → it is NOT persisted (avoids N identical copies in history).
        if kind != "system" and persist:
            persist_inject(sess, kind, wire["content"], node=_cur_node(),
                           after=_after())
        if kind == "observation":
            # An image READ by a tool (fs.read path line in the observation)
            # reaches a vision model exactly like a chat attachment: convert
            # this live wire message AFTER the text persist above, so the
            # session store keeps text only (never base64) while every later
            # model call of THIS turn sends the pixels. Same owner as
            # attachments — _inject_vision_blocks — never a second path.
            try:
                _conv = _inject_vision_blocks([msgs[-1]], model, sess=sess)
                if _conv and isinstance(_conv[-1], dict):
                    msgs[-1] = _conv[-1]
            except Exception:  # noqa: BLE001 — vision must never break a turn
                # Never degrade silently: if conversion itself fails, the
                # model still gets an explicit cannot-see note on the wire.
                try:
                    _last = msgs[-1] if msgs else {}
                    if isinstance(_last, dict) and isinstance(_last.get("content"), str) \
                            and "You CANNOT see these images" not in _last["content"]:
                        msgs[-1] = dict(_last, content=_last["content"] +
                            "\n\n[harness] An image was read from disk but could NOT "
                            "be delivered to this session's model. You CANNOT see "
                            "these images \u2014 say so plainly and never invent a "
                            "description.")
                except Exception:  # noqa: BLE001
                    pass

    def _withdraw(content):
        """The harness dropped a message before the next model call (JAG-465 trim).

        It was never received, so the chip (live) and its persisted record
        (reload) go with it — the label must never outlive the wire message.
        """
        text = str(content or "")
        try:
            on_event("harness.drop", session=sess["id"], text=text)
        except Exception:  # noqa: BLE001 — a notice must never break a turn
            pass
        try:
            drop_inject(sess, text)
        except Exception:  # noqa: BLE001
            pass

    def _goal_close_round():
        """JAG-504: ONE goal-closure round before a /goal turn is accepted.

        The FURTHER control layer a `/goal` turn earns: when the plan is
        evidence-backed complete and the turn is about to close, the agent faces
        its own last response anchored to the goal objective AND the operator's
        original request. `httpapi._goal_end` verifies the goal independently, so
        without this round a goal the harness would mark INCOMPLETE is only fixed
        by the operator by hand after the turn. Fires at most once per turn.
        Returns True when it injected (the caller must `continue`).
        """
        nonlocal _goal_close_used
        if _goal_close_used or not goal_mode or is_aborted(sess["id"]):
            return False
        try:
            if not taskgraph.goal_complete(taskgraph.load(sess["id"])):
                return False
        except Exception:  # noqa: BLE001 — the layer is a check, never a blocker
            return False
        _goal_close_used = True
        msgs.append({"role": "assistant", "content": answer})
        _inject(_goal_closure_prompt(message, _goal_rec_objective(sess)),
                "closure-check")
        return True

    def _trim_midturn():
        """JAG-465: keep ONE long agentic turn inside the model's window.

        Auto-compaction is evaluated at the START of a turn, so a turn that begins
        near 30% and runs dozens of tool rounds can climb past the 70% trigger with
        nothing to stop it — the operator saw a chat at 75% "near threshold" that
        never compacted. Between rounds we drop the OLDEST entries of THIS turn
        (harness observations and earlier assistant tool-call echoes) while never
        touching the system prompt, the user's own turns, or the last few entries.
        Returns the number of dropped entries (0 when nothing was needed).

        2026-12-08: the drop loop alone could never save a session that INHERITED
        an oversized transcript. It only removes entries THIS turn appended (from
        `_turn_base` on), so when the turn began already over the trigger there was
        nothing trimmable and the loop returned 0 on its first round. Measured on
        session `architect`: 91% of the model budget held for a whole 655 s / 7-round
        turn, and `context.auto_compact` fired only when the NEXT http request
        happened to arrive — a compaction that depends on when a request lands is not
        a trigger. So when trimming cannot reach the limit, run the REAL compaction
        here and adopt it, exactly as the manual `context.compact` path does
        (`_sync_compacted_turn` below).
        """
        nonlocal msgs, _turn_base, ctx_stats, _midturn_ineffective
        try:
            _budget = context_budget(model)
            if not _budget:
                return 0
            from longrun.model import context_engine as _ce

            def _used():
                # JAG-465-fix: the router's REAL prompt_tokens is what decides
                # the trim; the chars/4 sum stays only as the cold-session
                # fallback. Sizing a budget with a proxy while the true number
                # already sits in `_REAL_PROMPT_TOKENS` was a second truth.
                #
                # 2026-12-08 (the threshold never fired mid-turn): PREFERRING the
                # router's number is only sound at TURN START, where it describes
                # the prompt this turn inherits. `_record_usage` overwrites it AFTER
                # a model call returns, so between two calls of the SAME turn the
                # stored number describes the PREVIOUS request and cannot see the
                # tool observations appended since — a 30k-token `fs.read` or a
                # `shell.exec` dump was invisible to the guard. Before the first
                # call of a turn it is not stale but EMPTY, so a resumed session
                # reported 0 and the trigger could not be reached at all.
                # The estimate is computed over the very list about to be sent and
                # does include every appended entry, so the comparison takes the
                # MAX: the router's number still wins when it is larger (JAG-86,
                # its own tokenizer), and a stale or absent one can no longer make
                # the prompt look smaller than what will be spent.
                _est = sum(_ce.count_tokens(m.get("content")) for m in msgs)
                _real = real_prompt_tokens(sess["id"])
                if isinstance(_real, (int, float)) and _real > _est:
                    return int(_real)
                return _est

            _limit = int(_budget * (float(_rllm.AUTOCOMPACT_PCT) / 100.0))
            if _used() <= _limit:
                return 0
            _keep = 6                     # never trim the recent working set
            _dropped = 0
            _dropped_wire = []
            while len(msgs) - _turn_base > _keep and _used() > _limit:
                _idx = None
                for _i, _m in enumerate(msgs[_turn_base:]):
                    if len(msgs) - _turn_base - _i <= _keep:
                        break
                    _c = _m.get("content")
                    _c = _c if isinstance(_c, str) else ""
                    if _m.get("role") == "system":
                        continue
                    if _c.startswith(HARNESS_MARK) or _m.get("role") == "assistant":
                        _idx = _turn_base + _i
                        break
                if _idx is None:
                    break
                _gone = msgs[_idx]
                del msgs[_idx]
                _dropped += 1
                if str((_gone or {}).get("content") or "").startswith(HARNESS_MARK):
                    _dropped_wire.append(_gone.get("content"))
            # 2026-11-05: a dropped harness message is NEVER received by the model,
            # so its chip cannot survive — withdraw it live and on reload.
            for _w in _dropped_wire:
                _withdraw(_w)
            # P1 (N9): the trim is capped by the _keep window — if even after
            # dropping everything trimmable the context is still over the
            # trigger, leave a DURABLE reason in the transcript (a plain
            # observation note) so a later stop cannot hide the overflow.
            # The drop loop only bought what THIS turn added; the inherited
            # transcript is untouched by it. Compact it for real now, and only
            # report an overflow when even that leaves the prompt over the limit.
            if _used() > _limit and not is_aborted(sess["id"]) and _midturn_ineffective < _MIDTURN_COMPACT_MAX_INEFFECTIVE:
                try:
                    # 2026-12-13: the basis is `min(prompt, window)` — `target_pct`
                    # is a share of the prompt BEFORE compaction (was the window),
                    # capped at the window so an over-limit prompt still shrinks.
                    # See `_midturn_compact`.
                    _cstats = _midturn_compact(sess, min(_used(), _budget), _budget)
                    if _midturn_compact_ineffective(_cstats):
                        _midturn_ineffective += 1
                    else:
                        _midturn_ineffective = 0
                    if int((_cstats or {}).get("compacted") or 0):
                        msgs, _turn_base, _new_ctx = _sync_compacted_turn(
                            sess, msgs, _turn_base, message, tool_ctx, model,
                            autonomous)
                        if _new_ctx is not None:
                            ctx_stats = _new_ctx
                        _inject("[harness] auto-compacted mid-turn: %d -> %d tokens "
                                "(%s -> %s messages) so this turn keeps room to "
                                "answer. The oldest turns were merged into the "
                                "leading summary block; the persistent task list is "
                                "unaffected."
                                % (int((_cstats or {}).get("input_tokens") or 0),
                                   int((_cstats or {}).get("tokens_after") or 0),
                                   (_cstats or {}).get("messages_before"),
                                   (_cstats or {}).get("messages_after")),
                                "observation")
                except Exception:  # noqa: BLE001 — a compaction never breaks a turn
                    pass
            if _used() > _limit and getattr(_rllm, "COMPACT_OVERFLOW_NOTE"):
                _inject("[harness] context_overflow_after_compaction: this turn "
                        "exceeded the model window even after trimming %d older "
                        "step(s); the recent working set (last %d entries) could "
                        "not be dropped, so the model is answering from a clipped "
                        "context. The full transcript is on disk and the task "
                        "list is unaffected." % (_dropped, _keep), "observation")
            return _dropped
        except Exception:  # noqa: BLE001 — trimming must never break a turn
            return 0

    def _guard_window():
        """Keep the prompt under the auto-compact trigger before ONE model call.

        2026-12-08 (operator: "autocompaction is failing, is not working when the
        threshold in session occurs"): the threshold guard was reachable from ONE
        place — the keepgoing round boundary, inside `if work_steps >= max_steps`,
        i.e. gated on TOOL-BUDGET EXHAUSTION. `max_steps` is 32 (config/tools.yaml
        `chat_tool_steps`), so a turn could append a dozen large tool observations
        and call the model at 91% of the window eleven times before the guard was
        ever consulted: the trigger was a property of the budget counter, never of
        the context. That is the same defect `_midturn_compact` fixed one layer
        down, still present one layer up.

        The guard belongs to the model CALL, which is the only place the window is
        actually spent — so it runs before every one of them. `_trim_midturn` is
        cheap when it is not needed (one token count, then `return 0`), and the
        real compaction only starts once the prompt is over the trigger, so this
        adds no model work to a healthy turn. Returns the number of dropped
        entries; the operator-facing notice is injected here so both call sites
        cannot drift apart.
        """
        _tr = _trim_midturn()
        if _tr:
            _inject("The harness trimmed %d older step(s) from this turn's context "
                    "to stay inside the model window. Continue from your current "
                    "step; the persistent task list is unaffected." % _tr,
                    "observation")
        return _tr

    # JAG-166/JAG-465: publish the assembled system prompt ONCE per session and
    # again only when it CHANGES — re-publishing the whole prompt on every user
    # message flooded the chat with an identical wall of text. The prompt itself is
    # sent to the model on every request (the API is stateless): this is a display rule, not a context change.
    # 2026-11-05: the chip carries the prompt VERBATIM (never a "prompt updated"
    # summary — the label must show only what is sent).
    # 2026-11-10: the dedupe state is the SESSION field (`sys_prompt_hash`), so a
    # restart no longer re-announces an unchanged prompt (see `publish_system_prompt`).
    publish_system_prompt(sess, msgs, on_event)
    # 2026-12-08 (operator: GitLens' *"Conflicts Detected"*, and *"the harness has the
    # obligation to send a message"*): a paused merge/rebase/cherry-pick/revert is a
    # state the agent must never discover by accident or leave behind — the turn OPENS
    # with it. ONE message per distinct state (same op/head/files never repeats), reset
    # as soon as the operation is no longer in progress. The SAME `repogit.history_state`
    # the Source panel and the `git.conflicts` tool read, so nothing can disagree.
    try:
        _cws = chat_workspace(sess) or ""
        _ctop = None
        if _cws and os.path.isdir(_cws):
            from longrun.core import repogit as _rg
            _ctop = _rg.toplevel(_cws)
        if _ctop:
            _cf = _rg.history_state(_ctop)
            if _cf.get("in_progress"):
                _csig = "%s|%s|%s" % (_cf.get("op"), _cf.get("head"),
                                      ",".join(_cf.get("unmerged") or []))
                if sess.get("git_conflict_seen") != _csig:
                    sess["git_conflict_seen"] = _csig
                    _inject("A git operation is PAUSED here: %s. A paused tree is never "
                            "a finished turn: harmonise BOTH sides and continue "
                            "(`<op> --continue`), or abort it (`<op> --abort`), and say "
                            "in your summary which one you did." % _cf.get("summary"),
                            "conflict")
            else:
                sess.pop("git_conflict_seen", None)
    except Exception:  # noqa: BLE001 — a detection never breaks a turn
        pass
    # 2026-12-08 (operator: *"anche sto tool deve causare warning visibili … all'harness
    # che manda messaggio, così come i merging errors/conflicts"*): a DIRTY worktree with
    # NO live/known owner is the same hazard — uncommitted work nobody will finish. The
    # turn OPENS with it, once per state (`git_wip_seen`), reset when it is gone.
    try:
        _ww = []
        if _ctop:
            from longrun.core import repogit as _rgw
            _ww = _rgw.worktrees_report(_ctop).get("warnings") or []
        if _ww:
            _wsig = "|".join(sorted(str(w.get("summary") or "") for w in _ww))
            if sess.get("git_wip_seen") != _wsig:
                sess["git_wip_seen"] = _wsig
                # 2026-12-13: the notice text is ONE pure builder in `repogit` (next to
                # `wip_warnings`), so the harness relays a KIND-CORRECT remedy — a real
                # WIP keeps its tools, a `phantom-dir` gets the only act that works
                # (remove/move by hand), never the `git.salvage`/`git.worktree_remove` the
                # generic header used to offer for a folder git cannot see as a worktree.
                _inject(_rgw.wip_warning_notice(_ww), "wip-warning")
        else:
            sess.pop("git_wip_seen", None)
    except Exception:  # noqa: BLE001 — a detection never breaks a turn
        pass
    # JAG-170: buffer the live reasoning so each persisted tool card carries the
    # chain-of-thought that led to it — otherwise the COTs between tool calls
    # vanish on reload (they were only ever streamed, never stored).
    _think_buf = {"t": ""}
    _finished_cleanly = False
    _selfcheck_left = _SELFCHECK_MAX
    _failed_checked = False   # one failed-call verdict per turn (never a loop)
    _fta_used = False         # one failure-contract round per turn (never a loop)
    _evidence_used = False    # one evidence-gate round per turn (never a loop)
    _action_used = False      # one action-gate round per turn (never a loop)
    _intent_used = False      # one closing-check round when the reply ends on a plan
    # b984597b2f26: the close is graded against the operator's request THREAD (the original
    # ask plus the follow-ups), never only the current sentence, and once per turn
    # even when every step is closed and no artefact was written.
    _request_thread_text = _request_thread(sess, message)
    # 2026-12-30: does the CURRENT task already hold evidence? Computed ONCE at
    # turn start (before this turn's own tools) — a REMAINS continuation turn
    # inherits the task's evidence, so its EVIDENCE GATE stands down (see
    # `_prior_task_evidence`).
    _prior_evidence = _prior_task_evidence(sess, message)
    _request_verified = False
    # 2026-11-20: how many INDEPENDENT post-turn verifier rounds this turn has
    # already spent (bounded by `turn_verify.max_rounds`).
    _turn_verify_used = 0
    # 120fe6d79578: the LAST read-back text the harness produced this turn. It is what
    # turns the closure verdict from "check it yourself" into "you missed THIS".
    _review_known = ""
    _goal_close_used = False  # JAG-504: one goal-closure round per /goal turn
    _midturn_ineffective = 0  # consecutive ineffective mid-turn folds this turn
    _empty_streak = 0         # bounded retries for an EMPTY model message (max 2)
    # 2026-11-16: the streak alone was NOT a bound. A CONTINUE park resets it, and
    # any non-empty-but-useless reply resets it too, so one turn produced SEVEN
    # harness nudges (measured session b7329cccf94c, 22:21:29–22:21:53: six
    # "last message was EMPTY" retries + one CONTINUE, then chat.error).
    #
    # 2026-11-18 (round 95): the cumulative cap was also closing a turn whose
    # empties were separated by REAL WORK (tool, empty, tool, empty, tool, empty
    # — `ee49a1c6ebb0` C1/C3, red since at least 2026-11-17). The ceiling counts empties
    # NOT separated by work: a tool call between two empties is progress and resets
    # the count, a run of empties with no tool at all is the provider storm this
    # bound exists for. The streak cap is unchanged and the park stays bounded to
    # one. `_empty_total` also names the real count in the closing error.
    _empty_total = 0
    _empty_work_mark = _total_work_steps
    # Round 101: a reply the transport CUT as a repetition loop is a truncated
    # answer, not a finished one. One continuation round names the cut; the
    # second trip is persisted and the turn keeps whatever the model wrote.
    _repeat_retry_used = False
    # Round 102b (A54 r102 item 2): EVERY cut text this turn saw — the model can echo
    # one back with `stop`, and `turn_reply(longest=True)` can pick an earlier cut.
    _cut_texts = []
    _empty_parks = 0          # bounded CONTINUE rounds when the model keeps going blank
    # 2026-11-16: a REASONING-ONLY reply (long chain-of-thought, no content, no tool
    # call) must not become a text-retry loop against the SAME model. Measured
    # session b7329cccf94c (22:32–22:33): each turn sent four "EMPTY" retries plus
    # closure chatter while deepseek-v4.1-flash reasoned and stopped. The FIRST such
    # reply now fails over to the next model (no harness message at all).
    _reasoning_failover = False
    _reasoning_failover_used = False
    # 2026-11-16 (operator: "i modelli devono pensare"): a reasoning-only /
    # output-limit reply gets ONE same-model round that KEEPS the thinking and asks
    # for the answer — never an instruction to think less, which is what removed the
    # chain-of-thought from the transcript. Only the second one fails over.
    _reasoning_retry_used = False
    _think_action_used = False  # one round when the action hides in the reasoning
    _timeout_retried = False   # one retry when the MODEL CALL itself times out
    # J16.1 (B): a provider/model failure must never end the run abruptly — the
    # turn retries a BOUNDED number of times and every failed round is surfaced
    # with its precise control cause (call, error code, reason).
    # A cap the operator configures is still a BOUND: an unbounded value would
    # turn one dead provider into an infinite retry loop.
    _model_err_cap = max(0, min(10, _runtime_int("model_error_retries", 2)))
    _model_err_retries = 0   # per-CALL budget: reset by a successful model call
    # HA-6 (lot H): the third correction on the SAME point becomes advice — one
    # line of rules, or a clean session — instead of a fourth re-read of two wrong
    # attempts. Fires once per session, never resets anything.
    _corr_nth, _corr_target = _note_correction(sess, message)
    if _corr_nth == CORRECTION_REPEAT and not sess.get("corrections_notified"):
        sess["corrections_notified"] = True
        _inject(_third_correction_note(_corr_target), "correction")
    # 2026-12-13: a resumed turn whose tool was IN FLIGHT when the process died
    # (recorded by the checkpoint before the call) gets ONE plain observation:
    # the result is UNKNOWN — re-run the tool, never guess it. Only on resume,
    # once (the checkpoint then clears it).
    if isinstance(resume, dict) and isinstance(resume.get("pending_tool"), dict):
        _pt = resume["pending_tool"]
        _inject("Observation: tool %s was running when the service stopped; its "
                "result is UNKNOWN. RE-RUN the tool (it may or may not have "
                "completed) instead of assuming its outcome. Do not report it as "
                "done without running it again."
                % (_pt.get("tool") or "?"), "observation")
        if _turnstate is not None:
            _turnstate.checkpoint(sess["id"], pending_tool=None)
    # 2026-12-15 (evo/diagnostics-auto-triggers): the PREVIOUS turn's recorded
    # failures (`record_failure` / `report_model_failure`) are buffered here and
    # drained into THIS turn's context, so the retry starts knowing what broke
    # instead of repeating it. Drained once per turn; each note is one scrubbed
    # line. The drain never raises (a note is additive to the turn).
    # 2026-12-27 (operator): the ACTIVE diagnostics issues (the badge's list) are
    # announced ONCE, as a `[harness]` note, at THIS turn's context — never
    # mid-run, so a live turn is never interrupted. `queue_active_issue_notes`
    # dedupes by issue-set, so an unchanged set is not re-sent every turn.
    try:
        from longrun.core.diagnostics import queue_active_issue_notes as _qai
        _qai(str(sess.get("id") or ""))
    except Exception:  # noqa: BLE001 — a note is additive, never load-bearing
        pass
    try:
        from longrun.core.diagnostics import drain_auto_notes as _dan
        for _note in _dan(str(sess.get("id") or "")):
            # `_inject` adds the ONE `[harness] ` mark (harness_wrap) — never here.
            _inject(_note, "observation")
    except Exception:  # noqa: BLE001 — notes are additive, never load-bearing
        pass
    # 2026-12-14 (operator, 2026-12-15: "scrive narrative identiche a volte"):
    # the model often re-emits the SAME preamble before every call of a turn,
    # and when a batch turn's prose sits in the history it tends to copy it
    # verbatim on the NEXT turn too. Narration, not a new answer — only the
    # first copy is shown. `_last_say` holds the last shown narration for the
    # WHOLE turn: it is declared ONCE here, outside the round loop — declared
    # inside it was reset every round, so the dedupe could never fire across
    # rounds (the operator's screenshot: the same sentence above 2 turns).
    _last_say = {"t": ""}
    while goal_mode or iters < CHAT_TOOL_MAX_ITERS:
        # 2026-12-13 (operator: "IL RESTART DELL HARNESS NO DEVE UCCIDERE
        # NIENTE"): the step boundary. When the service is draining for a
        # restart, this turn PARKS here — never mid-step — with everything so
        # far durable (transcript flush + tool cards + this checkpoint). Boot
        # then continues THIS turn with these counters: no fake user message,
        # no error banner, no re-done steps. Without a drain this is only the
        # per-step checkpoint + flush that make the transcript kill-proof.
        try:
            from longrun.core import shutdown as _shutdown
            _draining = _shutdown.requested()
        except Exception:  # noqa: BLE001 — a drain probe must never break a turn
            _draining = False
        if _draining:
            try:
                _durable_flush()
            except Exception:  # noqa: BLE001
                pass
            if _turnstate is not None:
                _turnstate.park(sess["id"])
            on_event("chat.parked", session=sess["id"], iters=iters,
                     steps=_total_work_steps)
            return ({"role": "assistant", "content": "",
                     "meta": {"parked_by_shutdown": True,
                              "reason": "service_restart",
                              "model": model}}, model)
        if _turnstate is not None:
            # tools_completed deliberately NOT passed here: it is counted
            # on disk at clear_pending_tool mid-round; writing the
            # turn-entry snapshot back would erase those increments.
            _turnstate.checkpoint(sess["id"], iters=iters,
                                  work_steps=work_steps,
                                  total_work_steps=_total_work_steps,
                                  nudges=_announce_nudges)
        _durable_flush()
        # JAG-517: goal mode bypasses the iteration cap, so enforce its hard
        # wall-clock limit even when the model only emits harness todo actions.
        if goal_mode and time.time() - _kg_started >= _kg_wall_secs:
            _kg_stop_reason = "budget"
            break
        iters += 1
        # 2026-12-08: keep the live counters where a LATER `finish()` can find them
        # even when the turn dies outside this loop's own accounting (the error path
        # used to report "0 rounds · 0 steps"). In-memory only; no disk write.
        try:
            runmetrics.touch(sess["id"], iterations=iters,
                             steps=_total_work_steps)
        except Exception:  # noqa: BLE001 — a counter note must never break a turn
            pass
        # 2026-12-26 (operator; sessions 9524401f0c6b + architect): the
        # FACT-FREE stop. Evaluate the iteration that just finished: it
        # dispatched at least one call but `_progress_hashes` did not grow
        # — every observation was one the turn already held (identical
        # re-reads, re-polls, refused repeats answered from cache). Harness
        # injections (observation deliveries, nudges, closure-checks) touch
        # neither counter, so a rotating cast of them cannot launder a
        # zero-progress spin into "activity". Past the cap the turn stops
        # as `no_progress` — a BLOCKING stop (see `_blocked_stop`), so the
        # closure verifier cannot relaunch the spin it just measured.
        if _fact_mark is not None and _fact_free_cap > 0:
            if len(_progress_hashes) > _fact_mark:
                _fact_stale = 0
            elif _fact_attempts > _fact_att_mark:
                _fact_stale += 1
            if _fact_stale >= _fact_free_cap:
                # 2026-12-29 (operator): with steps OPEN this is a RECOVERY,
                # not a close — reset the spin counters, nudge a strategy
                # change, keep working. Bounded by keepgoing config
                # `no_progress_recoveries`; past it the honest stop below
                # stands and the verifier judges the close.
                _np_open = []
                try:
                    _np_open = [n for n in taskgraph.plan_nodes(
                        taskgraph.load(sess["id"]) or {})
                        if n.get("status") in taskgraph.OPEN_STATUSES]
                except Exception:  # noqa: BLE001
                    _np_open = []
                try:
                    _np_max = int((_kg.cfg() or {}).get(
                        "no_progress_recoveries", 0) or 0)
                except Exception:  # noqa: BLE001
                    _np_max = 0
                # 2026-12-29 (operator): recovery also fires with NO open
                # steps — an empty-plan turn spinning on identical refusals
                # (the 05:32 screenshot) must get the strategy-change nudge
                # and bounded extra rounds, not a bare no_progress stop.
                # The nudge text adapts (0 open -> write the plan / answer).
                if _np_recoveries < _np_max:
                    _np_recoveries += 1
                    _fact_stale = 0
                    _kg_stale = 0
                    _fact_mark = len(_progress_hashes)
                    _fact_att_mark = _fact_attempts
                    on_event("turn.no_progress_recovery", session=sess["id"],
                             rounds=_np_recoveries, open=len(_np_open),
                             empty_plan=not _np_open)
                    _inject(_no_progress_recovery_text(sess), "continue")
                    continue
                _kg_stop_reason = "no_progress"
                on_event("turn.no_progress", session=sess["id"],
                         rounds=_fact_stale, iters=iters,
                         attempts=_fact_attempts,
                         facts=len(_progress_hashes))
                break
        _fact_mark = len(_progress_hashes)
        _fact_att_mark = _fact_attempts
        # JAG-164: the tool budget is PER keepgoing round, not per turn. Before
        # this the turn hard-stopped the moment `work_steps` hit `max_steps`
        # (8 real tool calls) — the loop exited, the forced-final path produced a
        # prose answer and the persistent todos stayed stuck in 'doing' (session
        # 66c66e3c702d: 8 shells, answer "…scaffold incompleto", n2 never closed).
        # Now, when the budget is spent with OPEN steps, the continuation loop
        # decides whether to refill the tool budget or stop for a typed reason.
        if (tool_ctx or goal_mode) and work_steps >= max_steps:
            _g = taskgraph.load(sess["id"]) or {}
            _nodes = taskgraph.plan_nodes(_g)
            _open = [n for n in _nodes if n.get("status") in taskgraph.OPEN_STATUSES]
            # JAG-344: a PLAN-ONLY turn never continues. The master's own todos are
            # its DELEGATION plan, not work for it to close itself; the continuation
            # loop would otherwise nag it ("close every step with evidence") into
            # doing the whole job, bypassing the team. Stop here with a typed reason.
            if plan_only:
                _kg_stop_reason = "plan_only"
                on_event("plan.stopped", session=sess["id"], reason="plan_only",
                         open=len(_open), total=len(_nodes), rounds=_kg_rounds,
                         difficulty=_diff_level, duration_s=round(time.time() - _kg_started, 1))
                break
            _cur = _kg.state_hash(_nodes)
            # JAG-268: only a truly idle round (no tool AND no list change) is stale.
            # 2026-12-26 (operator; session 9524401f0c6b): "worked" now means
            # the round produced a NEW FACT (`_progress_hashes` grew), not
            # merely that a tool executed — a round of identical re-reads
            # executed plenty and progressed not at all, and the old
            # `work_steps > 0` reset hid every such round from this measure.
            # JAG-268's verification case is preserved: the FIRST check
            # returns a new observation, which IS a fact.
            _kg_stale = _next_stale(_kg_stale, _kg_prev, _cur,
                                    len(_progress_hashes) > _kg_fact_mark)
            _kg_fact_mark = len(_progress_hashes)
            _kg_override = None
            if _diff is not None and _kg_base:
                try:
                    _kg_override = {"keepgoing_max": _diff.rounds_for(
                        _kg_base, _diff_signals(message, used_tools, _kg_stale))}
                except Exception:  # noqa: BLE001
                    _kg_override = None
            _dec = _kg.decide(open_nodes=len(_open), rounds=_kg_charged, stale=_kg_stale,
                              started=_kg_started, aborted=is_aborted(sess["id"]),
                              blocked=any(n.get("status") == "blocked" for n in _nodes),
                              steer=has_steer(sess["id"]), override=_kg_override,
                              goal_mode=goal_mode,
                              goal_complete=(taskgraph.goal_complete(_g)
                                             if goal_mode else None),
                              goal_verified=(goal_verified(sess["id"]) if goal_mode else None), goal_steps=(len([n for n in _nodes if n.get('status') in taskgraph.OPEN_STATUSES]) + sum(1 for n in _nodes if n.get('status')=='done') if goal_mode else None), empty_reply=(_kg_stop_reason == 'empty_reply'),
                              # The bound lives in config (`runtime.goal_unverified_rounds`);
                              # `None` lets keepgoing read it, so no literal is duplicated here.
                              goal_unverified_rounds=None, no_progress_recoveries_used=_np_recoveries)
            if not goal_mode:
                # 2026-11-16: a STALE plan only earns a continuation when the turn
                # actually touched it. A one-line request answered with zero tools
                # (measured: session b7329cccf94c, "Reply with exactly: OK") used to
                # be dragged into a 7-task pivot and a chain of empty retries — the
                # answer was complete, the plan was not part of the request.
                if _user_pivot and not used_tools:
                    _dec = {"continue": False, "reason": "user_pivot"}
                else:
                    _dec = _pivot_decide(_user_pivot, _dec, len(_open), _pivot_state)
            if not _dec["continue"]:
                # 2026-12-05 (operator: the audit turn stopped at 12 steps and its
                # own answer said "not yet proven"). keepgoing decides on the TASK
                # LIST: with ZERO nodes it returns `goal_reached` no matter how much
                # work the turn actually did. A long turn with no list therefore
                # earns ONE harness-granted round to write it instead of closing on
                # an unverified answer — the plan is what makes the remaining work
                # visible to the continuation loop.
                if (not _nodes and not _plan_first_used and not goal_mode
                        and not plan_only and not autonomous and tool_ctx
                        and not is_aborted(sess["id"])
                        and _total_work_steps >= PLAN_FIRST_STEPS):
                    _plan_first_used = True
                    _kg_rounds += 1
                    _kg_charged += 1
                    work_steps = 0
                    _inject(_plan_first_text(_total_work_steps), "plan-first")
                    continue
                # DELIVERY FLOOR: one extra round, ONCE, when a hard stop leaves
                # open steps and an empty workspace (see `_stop_floor_text`).
                _floor = _stop_floor_text(sess, _deliv_since, _delivery_floor_used,
                                          _dec["reason"], len(_open),
                                          state=_deliv_state)
                if _floor:
                    _delivery_floor_used = True
                    _kg_rounds += 1
                    _kg_charged += 1
                    _inject(_floor, "continue")
                    continue
                _kg_stop_reason = _dec["reason"]
                on_event("plan.stopped", session=sess["id"], reason=_dec["reason"],
                         open=len(_open), total=len(_nodes), rounds=_kg_rounds,
                         difficulty=_diff_level, duration_s=round(time.time() - _kg_started, 1))
                break
            _kg_rounds += 1
            _kg_charged += 1
            _kg_prev = _cur
            work_steps = 0  # grant another round of tool calls
            # JAG-465: auto-compaction runs only at TURN START, so a long agentic turn
            # could climb past the trigger with nothing to stop it. Trim this turn's
            # oldest context between rounds and SAY SO, so the operator sees why.
            _guard_window()
            # Rules fingerprint at the keepgoing boundary: a manual edit to
            # a rules file mid-turn is otherwise invisible until next turn.
            try:
                _changed, _new_fp, _new_text = rules_fingerprint_changed(
                    sess, _sys_fp, tool_ctx=tool_ctx, model=model)
                if _changed:
                    _sys_fp = _new_fp
                    _inject("[harness] system rules changed mid-turn; reinjected:\n" + _new_text[:8000], "rules")
                    try:
                        publish_system_prompt(sess, [{"role": "system", "content": _new_text}], on_event)
                    except Exception:  # noqa: BLE001
                        pass
            except Exception:  # noqa: BLE001 — a fingerprint must never break a turn
                pass
            on_event("plan.continuing", session=sess["id"], round=_kg_rounds,
                     open=len(_open), total=len(_nodes), difficulty=_diff_level)
            if _dec.get("reason") == "pivot_sync":
                _inject(_pivot_sync_text(len(_open), _open_todo_brief(sess)[1]), "pivot")
            elif _dec.get("reason") == "no_progress_recovery":
                _np_recoveries += 1
                _kg_stale = 0
                _fact_stale = 0
                _inject(_no_progress_recovery_text(sess), "continue")
            elif _dec.get("reason") == "no_progress_recovery":
                _np_recoveries += 1
                _kg_stale = 0
                _fact_stale = 0
                _inject(_no_progress_recovery_text(sess) if not goal_mode else _goal_recovery_nudge(sess, stale=True), "continue")
            elif goal_mode and _dec.get("reason") == "goal_recovery":
                _inject(_goal_recovery_nudge(sess, stale=bool(_kg_stale)), "continue")
            elif goal_mode and _dec.get("reason") == "goal_unverified_retry":
                # 2026-12-12 (operator): the plan is COMPLETE, so the generic nudge
                # ("N task(s) remain open") would be a lie. What is missing is the
                # VERIFIER's own gap, already in `_goal_block`; the turn continues to
                # close it instead of handing the operator a badge.
                _inject(_goal_unverified_nudge(sess), "continue")
            elif not _open and has_steer(sess["id"]):
                # JAG-431r4b: a steer with an empty plan used to hit the
                # generic "CONTINUE — N task(s) are still OPEN" inject with
                # N=0 — contradictory. A steer-only continuation just needs
                # a nudge to act on the user's new directive.
                _inject(
                    "USER_STEER — the user typed a new directive while the "
                    "current task list has no open steps. Acknowledge it and "
                    "act on it now (start with `todo.write` if multi-step).",
                    "steer_only")
            else:
                _cont = ("CONTINUE — %d task(s) are still OPEN (the full list is in "
                         "'Harness state' at the end of your message). Work ONE step at a time: "
                         "mark the current step 'doing', do the work with a tool call, then mark "
                         "it 'done' with the concrete evidence via todo.update. Never redo a step "
                         "already marked [x]. %s%s"
                         % (len(_open), _next_open_line(sess),
                            # 2026-12-08: the objective closes the instruction, so a
                            # continue never outlives the goal it serves.
                            _goal_resend_tail(sess["id"])))
                # 2026-12-05: independent steps are the ONE case where "one at a
                # time" is the wrong shape — push the batch-of-subagents form once.
                _indep = _independent_open_nodes(_open)
                if len(_indep) >= 2 and not _fanout_used and not plan_only:
                    _fanout_used = True
                    _cont += "\n\n" + _fanout_text(_indep, sess=sess)
                _inject(_cont, "continue")
            continue
        # JAG-127b: inject any steering message typed while this turn was running.
        _drain_inbound(sess, msgs, _inject, on_event)
        # D-10 (operator, 2026-11-05: "Yes. [a finished job should announce
        # itself]"): a detached job that ended while this turn was alive reaches
        # the model HERE, as an observation — no `status` poll, no forgotten
        # handle. `persisted` marks the copy the watcher already wrote into the
        # transcript (no turn was running then), so the UI keeps one copy.
        try:
            from longrun.tools import bgjobs as _bgj
            for _bj in _bgj.announce(sess["id"]):
                _inject(_bgj.describe([_bj]) +
                        "\n\nContinue: use this result — call the next tool, or "
                        "report what the job produced.",
                        "observation", persist=not _bj.get("persisted"))
        except Exception:  # noqa: BLE001 — a notice must never break a turn
            pass
        collected = []
        # 2026-12-13 (operator: *"the last doesn't produce intermediate output, only at
        # the end … Trae gives it mid-through"*): the model's PROSE before a tool call is
        # its NARRATION ("Let me read the file", "Git state: …"), the live commentary a
        # modern harness (Trae, Claude Code) shows between tool cards. It used to be
        # DISCARDED — never streamed, never persisted — so a tool-calling turn showed
        # cards but no words. Extract it once per round and hang it on that round's first
        # tool card (live + reload). A message that is NOTHING but a call has no prose.
        _round_say = ""
        # `_last_say` (the last narration shown this turn) is declared ONCE
        # before the round loop — a per-round copy reset it every round and the
        # dedupe below could never fire (see the declaration).

        def _capture(ch, t, _c=collected):
            # JAG-65: stream the model's REASONING live, so a tool-calling turn
            # shows progress instead of dead air; buffer only answer text so raw
            # tool-call JSON is never streamed to the user.
            if ch == "think":
                _think_buf["t"] += t   # JAG-170: remembered for the next card
                on_delta("think", t)
            else:
                _c.append((ch, t))

        _t_model = time.time()
        # Round 166: the cheap model stays in control until evidence says the turn
        # is stalled. Escalation is once per turn; the large model continues from
        # the same state (a mid-turn escalation, not the paper's cold restart).
        if _mc is not None and _cascade.get("enabled") and not _cascade.get("escalated"):
            _dec = _mc.decide({
                "current": model,
                "escalated": False,
                "failure_streak": _fail_streak,
                "same_obs": max(_same_obs_n.values() or [0]),
                "invalid_streak": max(_invalid_streak, _empty_streak),
                "wall_seconds": time.time() - _cascade_started,
            }, _cascade)
            if _dec.get("escalate"):
                _cascade["escalated"] = True
                model = _dec["model"]
                publish("model.escalated", session=sess["id"],
                        small=_cascade.get("small"), large=model,
                        reason=_dec.get("reason"), signal=_dec.get("signal"),
                        value=_dec.get("value"), threshold=_dec.get("threshold"))
        # 2026-12-08: the trigger is checked HERE, immediately before the prompt is
        # spent, so it no longer depends on `work_steps >= max_steps` (the budget
        # counter) or on when the next HTTP request happens to land. See
        # `_guard_window`.
        _guard_window()
        _phase(on_event, sess["id"], "model", model=model)
        _requested_model = model
        _advance_from = model if _reasoning_failover else None
        try:
            answer, think, model = _server().stream_with_fallback(
                msgs, model, "chat", _capture, timeout=_model_call_timeout(),
                usage=chat_usage, cancel=_abort_now,
                reasoning_only_is_blank=_reasoning_failover,
                advance_from=_advance_from, on_failover=_on_failover,
                explicit=(_intended_model is not None and model == _intended_model),
                tools=_native_tools)
            # This call succeeded: the NEXT failure gets a full retry budget. (Reset
            # here, AFTER the call — resetting before it would zero the counter on
            # every retry and turn one dead provider into an endless loop.)
            _model_err_retries = 0
            _reasoning_failover = False
            _note_fallback(_requested_model, model)
        except Exception as _e:  # noqa: BLE001 — record the attempt, then surface it
            _record_usage(latency_ms=int((time.time() - _t_model) * 1000),
                          status="failed",
                          error="%s: %s" % (type(_e).__name__, str(_e)[:160]))
            if not _timeout_retried and _is_timeout_err(_e) and not is_aborted(sess["id"]):
                # A call that timed out is not a dead turn: measured 2026-11-01, two
                # GAIA samples were graded "no answer" after the model spent 300 s
                # reasoning and the loop re-raised. One bounded retry with a SHORT
                # instruction, then the normal failure path.
                _timeout_retried = True
                on_event("model.timeout", session=sess["id"],
                         error=str(_e)[:200], retry=True)
                _inject("Your previous attempt produced NOTHING — the model call hit "
                        "the time limit (this is the harness, not your reasoning "
                        "being wrong). Answer now in as few tokens as possible: no long "
                        "deliberation, no re-planning. State the value you already have, "
                        "or make ONE tool call.", "retry")
                continue
            # J16.1 (B): a model/provider failure is NOT the end of the run. The
            # failed round is surfaced with its precise control cause (the call that
            # failed, the classified error code, the reason) and the turn retries a
            # bounded number of times before the terminal classified error.
            # 2027-01-01 (session `architect`): attribute the failure to the
            # model that ACTUALLY refused. `stream_with_fallback` annotates
            # the raised error with `failed_model` (the chain's last real
            # failure); this handler used to classify and publish against the
            # SESSION's model, so an OpenRouter quota refusal surfaced as a
            # DeepSeek quota failure on a turn the operator ran on DeepSeek.
            _eff_model = getattr(_e, "failed_model", None) or model
            try:
                from longrun.core import diagnostics as _diag_msgs
                _m_issue = _diag_msgs.classify_model_error(_e, _eff_model, sess.get("id"))
            except Exception:  # noqa: BLE001 — a classifier must never break the turn
                _m_issue = {"code": "provider.request_failed",
                            "message": _exc_text(_e, 200)}
            _m_code = str(_m_issue.get("code") or "provider.request_failed")
            _m_reason = _exc_text(_m_issue.get("message") or _e)
            # A doomed call is not retried (quota / fatal / budget): the retry
            # disposition comes from the ONE classifier, never a second rule here.
            # The classifier takes the EXCEPTION (it reads `.code`, and
            # isinstance-checks TimeoutError/URLError) — handing it str(_e)
            # silently lost the status code and made a doomed 402/403 retryable.
            try:
                from longrun.model import rllm as _rllm_cls
                _m_cls = _rllm_cls.classify_retry(_e) or {}
            except Exception:  # noqa: BLE001 — a classifier must never break a turn
                _m_cls = {}
            _m_disp = str(_m_cls.get("disposition") or "unknown")
            _m_retryable = _m_disp in ("transient", "unknown")
            if (_m_retryable and _model_err_retries < _model_err_cap
                    and not is_aborted(sess["id"])):
                _model_err_retries += 1
                publish("model.error", session=sess["id"], model=_eff_model,
                        requested_model=model,
                        code=_m_code, error=_m_reason, disposition=_m_disp,
                        attempt=_model_err_retries, of=_model_err_cap,
                        stage="chat", retry=True)
                # Bounded backoff taken from the SAME classifier's budget: a
                # transient 503 hammered in a tight loop keeps the shared provider
                # down. The wait polls the abort flag, so Stop is honoured inside it
                # (both owners live in `rllm`: the budget and the jitter).
                try:
                    _m_wait = float(_m_cls.get("backoff") or 0.0)
                except (TypeError, ValueError):
                    _m_wait = 0.0
                if _m_wait > 0:
                    _m_until = time.time() + min(_m_wait, 30.0)
                    while time.time() < _m_until and not is_aborted(sess["id"]):
                        time.sleep(min(0.2, max(0.0, _m_until - time.time())))
                # Stop pressed DURING the wait must not buy one more call: the
                # retry is abandoned and the turn closes as an abort.
                if is_aborted(sess["id"]):
                    final_answer = _abort_label(abort_reason(sess["id"]))
                    break
                _inject("The model call FAILED (%s): %s. This is the MODEL CALL, not "
                        "your task — failed attempt %d of %d; the run continues. "
                        "Make the next tool call or answer now, or report the "
                        "blocker in plain prose if the provider stays unavailable."
                        % (_m_code, _m_reason, _model_err_retries, _model_err_cap),
                        "retry")
                continue
            # 2026-12-08: the exception behind a dead turn was DISCARDED — the
            # operator got "The model request failed. Review its provider settings"
            # and no traceback existed anywhere (session `architect`: an 8-minute
            # resumed turn died this way). Record the truth on its own event; the
            # operator-facing sentence stays the safe classified one.
            try:
                from longrun.core import diagnostics as _diag
                _diag.record_failure(_e, sess.get("id"), where="chat.model",
                                     run=getattr(trace, "id", None))
            except Exception:  # noqa: BLE001 — a record must never mask the failure
                pass
            # J16.1 (B): retries spent (or a non-retryable disposition) — the run
            # still does NOT die as a bare exception. The turn closes with the
            # PRECISE control cause as its reply (which call failed, its error
            # code, the reason, how many retries ran), the goal stays ACTIVE and
            # the session stays resumable instead of a silent stop.
            _kg_stop_reason = "model_error"
            publish("model.error", session=sess["id"], model=_eff_model,
                    requested_model=model, code=_m_code,
                    error=_m_reason, disposition=_m_disp,
                    attempt=_model_err_retries, of=_model_err_cap,
                    stage="chat", retry=False)
            on_event("chat.error", session=sess["id"], error=_m_reason,
                     code=_m_code)
            final_answer = (
                "The model call failed (%s): %s. Retried %d time(s) before stopping; "
                "nothing was lost — the session is resumable (send a message or "
                "/goal to continue)."
                % (_m_code, _m_reason, _model_err_retries))
            break
        finally:
            _phase(on_event, sess["id"], "idle")
        _record_usage(latency_ms=int((time.time() - _t_model) * 1000))
        _emit_context()  # JAG-98: live meter now uses the model's real count
        if is_aborted(sess["id"]):
            # JAG-129D: Stop interrupted the generation. No tool may run
            # after an abort: the turn is closed immediately with an explicit outcome.
            publish("chat.interrupted", session=sess["id"])
            # JAG-175: an abort can cut the model mid tool-call, so the buffered
            # answer may be RAW tool-call JSON. Never stream/persist that as the
            # user's reply — fall back to a neutral stop note.
            if answer and not looks_like_json_action(answer):
                for ch, t in collected:
                    on_delta(ch, t)
                final_answer = answer
            else:
                # 2026-12-12 (operator: *"why this stop? I didn't stop it"*): the
                # operator label is only TRUE when the operator asked. Every other
                # cause — a dropped client socket, a session delete/clear, a
                # Telegram /stop, a delegated stop — names itself instead of
                # accusing the human of pressing a button he never touched.
                final_answer = _abort_label(abort_reason(sess["id"]))
                on_delta("answer", final_answer)
            _kg_stop_reason = "user_stop"
            break
        if not (answer or "").strip():
            # An EMPTY model message is never an answer. Measured 2026-11-01 (GAIA
            # `ec09fa32`, ONE turn, empty reply, 33k tokens): the model spent its whole
            # message on the reasoning block, `strip_think` left nothing, and the
            # harness persisted the empty string as the turn's reply to the user.
            # Ask again, bounded, instead of closing on nothing.
            #
            # 2026-11-16: a REASONING-ONLY reply is escalated to a MODEL failover,
            # not to another text nudge — the model that just reasoned and stopped
            # will do it again, and each nudge costs a full-context call while the
            # chat fills with harness rows (measured session b7329cccf94c). No
            # message is appended: `stream_with_fallback` walks to the next model.
            #
            # 2026-11-16 (operator): every failure MODE gets its OWN message, and a
            # token-budget failure first asks the SAME model to think less. So:
            #   1. reasoning-only / finish_reason=length -> "think less" (same model);
            #   2. still failing -> a second, explicit message, then the failover;
            #   3. a completely blank reply -> its own message (provider defect).
            _finish = str((chat_usage or {}).get("finish_reason") or "")
            _rtok = (chat_usage or {}).get("reasoning_tokens")
            _budget = None
            try:
                _budget = _rllm.completion_max_tokens()
            except Exception:  # noqa: BLE001 — the message must never break the turn
                _budget = None
            _think_chars = len(str(think or ""))
            # 2026-11-16 (operator: "all that goes to llm I want to see in chat
            # history ... no hiding things"): the failed attempt is a thing that
            # HAPPENED. It is persisted as a UI-only card (never in `messages`, so it
            # is not re-sent) carrying the model and the reasoning it produced; the
            # live CoT used to vanish on reload.
            try:
                _att_mode = ("output-limit" if _finish == "length"
                             else ("reasoning-only" if _think_chars else "blank"))
                _att_args = {"model": model, "mode": _att_mode,
                             "finish_reason": _finish or None,
                             "reasoning_tokens": _rtok}
                persist_tool_card(
                    sess, "model.attempt", True, args=_att_args,
                    result=str(think or "")[:4000],
                    node=_cur_node(), after=_after())
                # Live twin of the persisted record: the card must appear NOW, not
                # only after a reload (the operator's chronological rule).
                on_event("tool.result", session=sess["id"], tool="model.attempt",
                         ok=True, args=_att_args, output=str(think or "")[:4000],
                         summary=_att_mode)
            except Exception:  # noqa: BLE001 — a record must never break the turn
                pass
            if _finish == "length" or _think_chars:
                if _finish == "length":
                    _why = ("the reply hit the completion envelope (max_tokens=%s%s)"
                            % (_budget or "?", "" if _rtok is None
                               else ", %s reasoning tokens" % _rtok))
                else:
                    _why = ("it was reasoning-only (%d chars of reasoning, no answer%s)"
                            % (_think_chars, "" if _rtok is None
                               else ", %s reasoning tokens" % _rtok))
                if not _reasoning_retry_used and not is_aborted(sess["id"]):
                    _reasoning_retry_used = True
                    # 2027-01-01 (mandate B): the retry is an ACT of the harness on
                    # the operator's turn, so it is stated as a NOTICE line, not left
                    # buried as one more `harness → LLM` chip: a heavy attachment can
                    # make the model exhaust its envelope, and the operator must see
                    # the harness react instead of a turn that silently costs 300 s.
                    _reasoning_retry_notice(sess, _why, model=model)
                    _inject("Your last message was EMPTY because %s. Keep the thinking "
                            "you already did and now EMIT the next tool call, or write "
                            "the answer as plain text — do not start a new analysis."
                            % _why, "retry")
                    continue
                if not _reasoning_failover_used and not is_aborted(sess["id"]):
                    _reasoning_failover_used = True
                    _reasoning_failover = True
                    _inject("The model produced no answer TWICE (%s). This turn "
                            "continues on the next configured model instead of asking "
                            "the same one again." % _why, "retry")
                    continue
            # Round 95: work between two empties resets the per-turn ceiling.
            if _total_work_steps != _empty_work_mark:
                _empty_total = 0
            _empty_work_mark = _total_work_steps
            _empty_streak += 1
            _empty_total += 1
            if _empty_streak <= 2 and _empty_total <= 2:
                _inject("The provider returned a BLANK message: no answer text and no "
                        "reasoning at all — a transport/provider defect, not your task. "
                        "Retrying the same request.", "retry")
                continue
            _empty_streak = 0
            # 2026-11-15: an OPEN plan outranks a model that keeps returning
            # nothing. Closing here is a TEXT-ONLY dead end: the forced close below
            # forbids tools and asks for prose, while the work needs a tool call
            # (measured 2026-11-14: the resumed Architect answered "the restart
            # message forced a plain-text answer … tool calls were off the table").
            # Bounded: ONE CONTINUE round with a fresh tool budget, interactive only.
            if (_empty_parks < 1 and not autonomous and not plan_only
                    and not is_aborted(sess["id"])):
                _on = _open_todo_brief(sess)[0]
                if _on:
                    _empty_parks += 1
                    _empty_streak = 0
                    work_steps = 0
                    _inject("CONTINUE — %d task(s) are still OPEN (the full list is "
                            "in 'Harness state'). %sYour last replies were empty, so "
                            "make the NEXT tool call now."
                            % (_on, _next_open_line(sess)), "continue")
                    continue
            _kg_stop_reason = "empty_reply"
            on_event("chat.error", session=sess["id"],
                     error="the model returned an empty message %d time(s) — no answer, "
                           "no tool call" % _empty_total)
            break
        # 2026-11-15: the cap above bounds CONSECUTIVE empty messages. Any reply
        # that carries something ends the streak — measured 2026-11-14 (the
        # Architect, resumed after a restart) TWO reasoning-only replies, a
        # successful 5-call batch, another batch, and then a third empty were
        # counted as one streak, so the resumed turn was force-closed with four
        # open steps and asked the operator to reply.
        _empty_streak = 0
        # Round 101: the transport CUT this reply as a repetition loop
        # (`model.runaway`, 13 events in 24 h on 2026-11-18). A truncated answer
        # presented as a finished one is a lie about completeness: persist the cut
        # and give the model ONE round that continues instead of repeating.
        if str((chat_usage or {}).get("finish_reason") or "") == "repetition":
            try:
                persist_tool_card(sess, "model.attempt", True,
                                  args={"model": model, "mode": "repetition"},
                                  result=str(answer or "")[-2000:],
                                  node=_cur_node(), after=_after())
                on_event("tool.result", session=sess["id"], tool="model.attempt",
                         ok=True, args={"model": model, "mode": "repetition"},
                         output=str(answer or "")[-2000:], summary="repetition")
            except Exception:  # noqa: BLE001 — a record must never break the turn
                pass
            if str(answer or "").strip():
                _cut_texts.append(str(answer or "").strip())
            if not _repeat_retry_used and not is_aborted(sess["id"]):
                _repeat_retry_used = True
                # Round 102 (A54 r101 item 1): the guard is a PERIODICITY test, so it
                # also cuts content that repeats a block on purpose (a table, a log
                # excerpt, a generated list — measured: 7 of 12 realistic shapes).
                # Saying "you started repeating yourself" asserted a defect the
                # transport cannot know; name what was measured instead.
                _inject("The transport CUT your last message at %d characters: the "
                        "same block appeared four times in a row. If that repetition "
                        "was intentional (a table, a log, a list), keep it shorter and "
                        "continue; otherwise continue from the last point that was "
                        "new." % len(str(answer or "")), "retry")
                continue
            # Round 102b (A54 r102 item 2): this cut IS what the turn may hand back
            # (`turn_reply` returns the last assistant message), so it must say it is
            # incomplete in the SAME text the operator reads — see the close path.
        if not _think_action_used and _reasoning_only_action(answer, think):
            # The action exists but lives in the reasoning channel: the harness cannot
            # execute a thought. Ask for it once, as a message.
            _think_action_used = True
            _inject("Your tool call was written INSIDE the reasoning block, where the "
                    "harness cannot run it — only a message emits an action. Emit that "
                    'call again as a normal message ({"action":"tool","tool":"<name>",'
                    '"args":{…}}), or answer the question if the work is really done.',
                    "retry")
            continue
        if goal_mode and time.time() - _kg_started >= _kg_wall_secs:
            _kg_stop_reason = "budget"
            break
        # JAG-132/134: adaptive best-of-N. More candidates are spent on a step and
        # the best is picked with the deterministic ranker (prm.rank_text). N grows
        # with the estimated task difficulty (compute-optimal). n=1 -> zero overhead.
        #
        # 4e35c91e43ef (measured 2026-11-06): the ranker scores TEXT quality, so it cannot
        # tell one ACTION's correctness from another's — two parseable actions both
        # score 0.9 and the tiebreak is `min(len/4000, 0.2)`, i.e. the longer string
        # wins. Spending a second full-context sample on every action step was 34.5%
        # of the token bill over three days (124M of 359M; 78% in the worst session)
        # and bought a verbosity preference. Extra candidates now go where the ranker
        # CAN discriminate — a prose answer — unless `bestofn.on_actions: true`
        # restores the old gate.
        _bn_actions = False
        try:
            from longrun.plan import bestofn as _bn
            _bn_cfg = _bn.cfg()
            _bn_actions = bool(_bn_cfg.get("on_actions"))
            _bN = _bn.n_of(c=_bn_cfg,
                           signals=_diff_signals(message, used_tools, _kg_stale))
        except Exception:  # noqa: BLE001
            _bN = 1
        try:
            _sample_this = _bn.spend_extra(_bN, _step_is_action(answer), _bn_cfg)
        except Exception:  # noqa: BLE001 — the policy is never a gate on the turn
            _sample_this = _bN > 1 and _step_is_action(answer)
        if _bN > 1 and _sample_this:
            _cands = [answer]
            # JAG-431r4b: each extra best-of-N sample refills `chat_usage` in
            # stream_with_fallback, and `_record_usage()` is only called once for
            # the first sample — every extra sample's tokens (and cost) were
            # silently dropped from the ledger.
            # `chat_usage` is CLEARED before every attempt, so after a sample it
            # holds THAT sample's own usage (never a running total): record it
            # verbatim. Provider-charged fields (`cost`/`cost_details`) must ride
            # along, otherwise the sample is priced less accurately than the rest.
            _USAGE_KEYS = ("prompt_tokens", "completion_tokens", "total_tokens",
                           "prompt_tokens_details", "timings", "cost",
                           "total_cost", "cost_details",
                           "prompt_cache_hit_tokens", "prompt_cache_miss_tokens",
                           "cache_read_input_tokens", "cache_creation_input_tokens")
            for _si in range(1, _bN):
                if goal_mode and time.time() - _kg_started >= _kg_wall_secs:
                    _kg_stop_reason = "budget"
                    break
                _phase(on_event, sess["id"], "model", model=model, bestofn=True)
                # B-5 (dd4eb28a7da4): ask the extra candidate for a DIFFERENT sample — same
                # messages at the same temperature returned the same answer, so the
                # fan-out paid 3-6x tokens to re-rank one candidate.
                _btemp, _bseed = _bn.sample_params(_si)
                _t2_start = time.time()
                try:
                    _a2, _t2, _m2 = _server().stream_with_fallback(
                        msgs, model, "chat", lambda ch, t: None,
                        timeout=_model_call_timeout(),
                        usage=chat_usage, cancel=_abort_now,
                        temperature=_btemp, seed=_bseed, on_failover=_on_failover,
                        explicit=(_intended_model is not None and model == _intended_model))
                except Exception:  # noqa: BLE001
                    break
                finally:
                    _phase(on_event, sess["id"], "idle")
                _note_fallback(model, _m2)
                _cands.append(_a2)
                # JAG-431r4b: price THIS sample's usage and emit it.
                # 4e35c91e43ef: the extra sample now carries its own latency and a persisted
                # `tag`, so the cost of test-time compute is auditable from the
                # ledger instead of being inferred from a zero-latency row.
                try:
                    _sample = {k: chat_usage[k] for k in _USAGE_KEYS
                               if chat_usage.get(k) not in (None, {}, 0)}
                    if _sample.get("prompt_tokens") or _sample.get("completion_tokens"):
                        from longrun.model import costs as _costs
                        _call = _costs.record(
                            sess["id"], _m2 or model, _sample,
                            getattr(trace, "id", None),
                            latency_ms=int((time.time() - _t2_start) * 1000),
                            tag="bestofn")
                        if _call:
                            on_event("cost.usage", session=sess["id"], call=_call)
                except Exception:  # noqa: BLE001
                    pass
                if goal_mode and time.time() - _kg_started >= _kg_wall_secs:
                    _kg_stop_reason = "budget"
                    break
                if (_a2 or "").strip() and not looks_like_json_action(_a2):
                    break  # a usable candidate already exists: stop spending compute
            if goal_mode and _kg_stop_reason == "budget":
                break
            _best, _scores = _bn.choose(_cands)
            if _best is not None and _best != answer:
                on_event("bestofn.chosen", session=sess["id"], n=len(_cands),
                         scores=[round(s, 3) for _, s in _scores])
                answer = _best
        act = extract_action(answer)
        # 2026-12-13: hang the round's NARRATION on its first tool card (see `_round_say`).
        # The prose BEFORE the call is the model's words; a message that is ONLY a call
        # yields "" (nothing is shown). A trailing call is cut so raw JSON never becomes
        # narration — the same split `_answer_from_reply` uses for the final reply.
        if not _round_say:
            try:
                _say_cand = _reply_prose_before_call(_visible_reply(answer))
                if _say_cand and not looks_like_json_action(_say_cand):
                    _say_norm = " ".join(str(_say_cand).split())
                    if _say_norm and _say_norm != _last_say["t"]:
                        _round_say = _say_cand
                        _last_say["t"] = _say_norm
            except Exception:  # noqa: BLE001 — narration must never break a turn
                _round_say = ""
        # HARNESS-ACTION EMPTY PAYLOAD (2026-12-17): a harness action is applied by
        # the LOOP, so it has no registry schema — `_native_tool_schemas()` never
        # offers it, and a flash model emits the NATIVE call with `arguments={}`
        # (measured: architect msg 850 — `{"action":"tool","tool":"todo.update",
        # "args":{},"_native":true}`). The branches below run BEFORE the tool lane's
        # gate, so that empty call was DISPATCHED instead: the card fabricated
        # `{"steps": []}` and the model was told only "no steps received" — never the
        # required payload, and `_native` was already stripped by `normalize_action`.
        # Gate it HERE with the ONE empty-call note + schema offer the tool lane uses.
        _ha_empty = ""
        if isinstance(act, dict) and act.get("action") in HARNESS_ACTION_NAMES:
            _ha_req = _empty_required(act["action"])
            # Only a PRESENT, TRUTHY required value is a payload: a missing arg and a
            # void list (`steps: []`) are the same malformed action, taught the same.
            _ha_args = {k: act.get(k) for k, _t in _ha_req if act.get(k)}
            _ha_offered = (_offer_native_schema(act["action"], _native_tools,
                                                _native_added)
                           if (act.get("_native") and not _ha_args) else False)
            _ha_empty = _empty_call_note(act["action"], _ha_args, act,
                                         native_offered=_ha_offered)
        if _ha_empty:
            _ha_action = act["action"]
            _empty_streak += 1
            _empty_counts[_ha_action] = _empty_counts.get(_ha_action, 0) + 1
            msgs.append({"role": "assistant", "content": answer})
            on_event("tool.empty_args", session=sess["id"], tool=_ha_action,
                     streak=_empty_counts[_ha_action],
                     malformed=bool(act.get("args_error")))
            if _empty_counts[_ha_action] > 1:
                _inject(("`%s` again with no %s (empty call #%d this turn) — Emit "
                         "exactly: %s")
                        % (_ha_action, _empty_missing_names(_ha_action),
                           _empty_counts[_ha_action], _empty_template(_ha_action)),
                        "retry")
            else:
                _inject(_ha_empty, "retry")
            work_steps += 1
            continue
        if isinstance(act, dict) and act.get("action") == "todo.write":
            _user_pivot = False   # JAG-189: the model re-engaged the plan
            try:
                n, _tw_err = apply_chat_todos(sess, act, on_event, after=_after(),
                                              say=(_round_say or None))
            except Exception as _lane_exc:  # noqa: BLE001 — a lane failure never ends the run
                n, _tw_err = 0, _lane_failure(sess, on_event, "todo.write", _lane_exc)
            _invalid_streak = 0
            msgs.append({"role": "assistant", "content": answer})
            if _tw_err:
                # the empty-payload refusal already answered ok=False; a cheerful
                # "Task list saved (0 new step(s))" nudge here was the positive
                # feedback that kept the model re-issuing the void call.
                _inject("[harness] " + _tw_err, "nudge")
                continue
            _on = _open_todo_brief(sess)[0]
            _saved = ("Task list saved (%d new step(s)) — it is YOURS to keep current. "
                      "%d step(s) open — the full list is in your Harness state. %s"
                      "A step must describe work STILL TO DO: if you already "
                      "did that work in this turn, mark it 'done' NOW with the concrete evidence "
                      "— never leave finished work as an open step. Otherwise start with the "
                      "FIRST open step: mark it 'doing' before you start it, do the work, then "
                      "'done' with concrete evidence."
                      % (n, _on, _next_open_line(sess)))
            # 2026-12-05: the moment a plan is written is the moment to choose the
            # SHAPE of the work. Independent steps (no deps/parent between them) run
            # as ONE batch of subagents — the same parallel cards TRAE showed —
            # instead of a serial round each. One push per turn.
            try:
                _indep = _independent_open_nodes(taskgraph.plan_nodes(
                    taskgraph.load(sess["id"]) or {}))
            except Exception:  # noqa: BLE001 — a nudge must never break a turn
                _indep = []
            if len(_indep) >= 2 and not _fanout_used and not plan_only:
                _fanout_used = True
                _saved += "\n\n" + _fanout_text(_indep, sess=sess)
            _inject(_saved, "nudge")
            continue
        if isinstance(act, dict) and act.get("action") in ("todo.update", "todo.replan"):
            # JAG-75: the model advances its own plan mid-run (in_progress → done
            # with evidence), or briefly re-plans. Then it must resume the plan.
            _user_pivot = False   # JAG-189: the model re-engaged the plan
            _invalid_streak = 0
            _node_here = _cur_node()   # JAG-190: nest the card where it happened
            if act["action"] == "todo.update":
                try:
                    _n_ch, _errs = _apply_chat_todo_updates(
                        sess, act, on_event, node=_node_here, after=_after(),
                        say=(_round_say or None))
                except Exception as _lane_exc:  # noqa: BLE001 — a lane failure never ends the run
                    _n_ch, _errs = 0, [_lane_failure(sess, on_event, "todo.update",
                                                     _lane_exc)]
                nudge = _nudge_open_todos(sess, errors=_errs, changed=_n_ch)
            else:
                try:
                    _apply_chat_replan(sess, act, on_event, node=_node_here,
                                       after=_after(), say=(_round_say or None))
                except Exception as _lane_exc:  # noqa: BLE001 — a lane failure never ends the run
                    _lane_failure(sess, on_event, "todo.replan", _lane_exc)
                nudge = ("Plan updated. Now resume following the plan from where you "
                         "left off; do not re-plan again unless something really changed.")
            msgs.append({"role": "assistant", "content": answer})
            _inject(nudge, "nudge")
            continue
        if isinstance(act, dict) and act.get("action") == "subagent":
            # JAG-189: synchronous delegation — spawn ONE child run, wait for it,
            # feed its summary back. Counts as a real work step (it is real work).
            if plan_only:
                # JAG-344: the master's plan turn must not spawn subagents either.
                msgs.append({"role": "assistant", "content": answer})
                _inject("SYSTEM (harness) — PLAN-ONLY turn: spawning subagents is not "
                        "allowed while planning. Record the plan and stop.", "nudge")
                work_steps += 1
                _total_work_steps += 1
                continue
            work_steps += 1
            _total_work_steps += 1
            used_tools.append("subagent")
            _claim_step(sess, on_event)   # 3822e472b668: the step a delegation works is `doing`
            _th = str(act.get("thought") or "").strip()
            if _th:
                _think_buf["t"] += _th + "\n"
                on_delta("think", _th + "\n")
            try:
                obs = _apply_chat_subagent(sess, act, on_event, node=_cur_node(),
                                           after=_after(), state=_deliv_state,
                                           say=(_round_say or None))
            except Exception as _lane_exc:  # noqa: BLE001 — a lane failure never ends the run
                obs = _lane_failure(sess, on_event, "subagent", _lane_exc)
            msgs.append({"role": "assistant", "content": answer})
            _inject(obs + "\n\nContinue: call the next tool, or report the result.",
                    "observation")
            continue
        if isinstance(act, dict) and act.get("action") == "dispatch":
            # RETIRED (evo/retire-dispatch): `dispatch` is entirely contained in
            # `agentcall.launch` (detached job + assigned_by + placeholder-aim
            # refusal + subtree scope). Never execute it — point at the tool.
            msgs.append({"role": "assistant", "content": answer})
            _inject("SYSTEM (harness) — `dispatch` is retired: use the `agentcall` tool "
                    "(`agentcall.launch {\"agents\":[\"<A-id>\"],\"aim\":\"<subtask>\"}`), "
                    "then `agentcall.read` / `agentcall.wait`.", "nudge")
            work_steps += 1
            _total_work_steps += 1
            continue
        if isinstance(act, dict) and act.get("action") == "goal":
            # 2026-11-28 (operator): a LEAD hands a DIRECT REPORT the SAME durable
            # goal the `/goal` slash command creates (one backend: `plan/goal.py`),
            # and reads/edits its live steps — the job/routine `goal` field is a
            # delegation BRIEF (an aim), a different object. This action is what
            # makes the two distinguishable, and what `/goal` could never do from
            # inside a turn.
            if plan_only:
                # The master's plan turn decomposes and stops: authoring work on a
                # teammate is execution, not planning.
                msgs.append({"role": "assistant", "content": answer})
                _inject("SYSTEM (harness) — PLAN-ONLY turn: setting a goal on a "
                        "teammate is not allowed here. Record the plan and stop.", "nudge")
                work_steps += 1
                _total_work_steps += 1
                continue
            # A `get` is a READ, not a work step (like any tool call); every
            # mutating op (set/edit/pause/resume/delete) is real work.
            _gop = str(act.get("op")
                       or (act.get("args") if isinstance(act.get("args"), dict) else {})
                       .get("op") or "get").strip().lower()
            if _gop not in ("get", "read", "status", "show"):
                work_steps += 1
                _total_work_steps += 1
            used_tools.append("goal")
            _th = str(act.get("thought") or "").strip()
            if _th:
                _think_buf["t"] += _th + "\n"
                on_delta("think", _th + "\n")
            try:
                obs = _apply_chat_goal_action(sess, act, on_event, node=_cur_node(),
                                              after=_after(), state=_deliv_state,
                                              say=(_round_say or None))
            except Exception as _lane_exc:  # noqa: BLE001 — a lane failure never ends the run
                obs = _lane_failure(sess, on_event, "goal", _lane_exc)
            msgs.append({"role": "assistant", "content": answer})
            _inject(obs + "\n\nContinue: call the next tool, or report the result.",
                    "observation")
            continue
        _ask = _human_ask_args(act)
        if _ask is not None:
            # EV-39: the card exists because the AGENT asked for it. The turn ends
            # here; the reply the operator sees is the question, not the model's
            # prose (which may still be a half-written summary).
            _q = str(_ask.get("question") or "").strip()
            # HITL-BATCH (2026-11-05): a human.ask item inside a batch used to
            # end the turn BEFORE the batch ran, so the independent calls of the
            # same batch were lost. Run them first, then decide (card or nudge).
            _rest = _batch_without_human(act)
            if _rest is not None:
                try:
                    _obs_rest = _apply_chat_batch(sess, _rest, on_event, api_v02,
                                                  node=_cur_node(), after=_after(),
                                                  hist=msgs, state=_deliv_state,
                                                  autonomous=autonomous,
                                                  say=(_round_say or None))
                    if _obs_rest:
                        _inject(_obs_rest, "observation")
                except Exception:  # noqa: BLE001 — the card must never be lost
                    pass
            from longrun.tools import tools as _tmod_hitl
            _bad = _tmod_hitl.human_question_problem(_q)
            if _bad:
                msgs.append({"role": "assistant", "content": answer})
                _inject("human.ask was NOT sent: %s. State, in one sentence, the "
                        "single decision you need from the operator — a real "
                        "question, not a placeholder — and call it again."
                        % _bad, "nudge")
                continue
            if (autonomous and not goal_mode) or (bool(sess.get("system")) and not goal_mode):
                # JAG-295 parity: a JOB/routine has nobody attached, so parking it
                # for a human would hang the run. The agent must decide itself.
                # 2026-11-05 (operator: "the human in the loop page appeared in A1
                # session … I don't want that"): the same is true for the SYSTEM
                # agent (architect / A1) — it is the automation turn other
                # agents and the WebUI dispatch into, and a card there parks a
                # workflow with nobody guaranteed to answer it.
                msgs.append({"role": "assistant", "content": answer})
                _inject("HUMAN IN THE LOOP is unavailable here: nobody is attached "
                        "to this turn (a job, a routine, or the system agent). Decide "
                        "with what you have — mark the step 'done' with the evidence, "
                        "or 'superseded' with a reason — and finish.", "nudge")
                continue
            _steps = [{"id": "", "label": str(x).strip()}
                      for x in (_ask.get("steps") or []) if str(x).strip()][:8]
            if not _steps:
                try:
                    _ga = taskgraph.load(sess["id"]) or {}
                    _steps = [{"id": n.get("id"), "label": n.get("label", "")}
                              for n in taskgraph.plan_nodes(_ga)
                              if n.get("status") in taskgraph.OPEN_STATUSES][:8]
                except Exception:  # noqa: BLE001 — the card must never break a turn
                    _steps = []
            _hitl = {"reason": "asked", "question": _q, "open": _steps,
                     "open_total": len(_steps),
                     "options": [str(o) for o in (_ask.get("options") or [])][:6]}
            # 2026-11-21 (operator): the human.ask CALL must APPEAR and REMAIN in
            # the chat — it is a real tool call, so it renders as the SAME inline
            # card as every other tool (the `apply_chat_todos` convention), and it
            # is PERSISTED (`persist_tool_card`) so a reload rebuilds it. The turn
            # still ENDS on the call: the form below carries the DECISION, this card
            # is the RECORD of the call that asked for it.
            _ask_args = {"question": _q,
                         "steps": [str(x).strip() for x in (_ask.get("steps") or [])
                                   if str(x).strip()],
                         "options": list(_hitl["options"])}
            on_event("tool.call", session=sess["id"], tool="human.ask",
                     args=_ask_args, inline=True, say=(_round_say or None))
            on_event("tool.result", session=sess["id"], tool="human.ask", ok=True,
                     exit_code=0, backend="harness", args=_ask_args, output=_q,
                     summary="waiting for the operator's decision")
            persist_tool_card(sess, "human.ask", True, args=_ask_args, result=_q,
                              exit_code=0, backend="harness", node=_cur_node(),
                              after=_after(), say=(_round_say or None))
            # 2026-11-11: the card must carry the DECISION, not a generic form — the
            # question and the options the agent proposed ride the event too (the
            # synthesized reply that repeats them is persisted, never streamed).
            on_event("hitl.request", session=sess["id"], reason="asked",
                     question=_q, open=_steps, total=len(_steps),
                     options=_hitl["options"], rounds=_kg_rounds)
            msgs.append({"role": "assistant", "content": answer})
            break
        _batch = batch_items(act) if isinstance(act, dict) else []
        if isinstance(act, dict) and act.get("action") == "batch" and _batch:
            # JAG-533: several INDEPENDENT calls in one turn, run concurrently.
            if len(_batch) < 2:
                # A one-item batch is just a normal call — but it must reach
                # the SAME branch a bare action would (BATCH-BUG: a batch
                # wrapping a single dispatch fell through to the tool path and
                # the delegation died silently).
                act = normalize_action(
                    dict(_batch[0], thought=act.get("thought")))
                _single = (str(act.get("action") or "").strip().lower()
                           if isinstance(act, dict) else "")
                if _single == "dispatch":
                    msgs.append({"role": "assistant", "content": answer})
                    _inject("SYSTEM (harness) — `dispatch` is retired: use the `agentcall` tool "
                            "(`agentcall.launch {\"agents\":[\"<A-id>\"],\"aim\":\"<subtask>\"}`).", "nudge")
                    work_steps += 1
                    _total_work_steps += 1
                    continue
                if _single == "subagent" and not plan_only:
                    work_steps += 1
                    _total_work_steps += 1
                    used_tools.append("subagent")
                    _th = str(act.get("thought") or "").strip()
                    if _th:
                        _think_buf["t"] += _th + "\n"
                        on_delta("think", _th + "\n")
                    obs = _apply_chat_subagent(sess, act, on_event,
                                               node=_cur_node(),
                                               after=_after(), state=_deliv_state,
                                               say=(_round_say or None))
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(obs + "\n\nContinue: call the next tool, or report the result.",
                            "observation")
                    continue
                if _single == "subagent" and plan_only:
                    msgs.append({"role": "assistant", "content": answer})
                    _inject("SYSTEM (harness) — PLAN-ONLY turn: spawning subagents is not allowed here. "
                            "Record the plan and stop.", "nudge")
                    work_steps += 1
                    _total_work_steps += 1
                    continue
                elif plan_only:
                    msgs.append({"role": "assistant", "content": answer})
                    _inject("SYSTEM (harness) — PLAN-ONLY turn: batching calls is not "
                            "allowed while planning. Record the plan and stop.", "nudge")
                work_steps += 1
                _total_work_steps += 1
                continue
            else:
                work_steps += 1
                _total_work_steps += 1
                _fact_attempts += len(_batch)  # every item is an issued call
                used_tools.append("batch")
                _th = str(act.get("thought") or "").strip()
                if _th:
                    _think_buf["t"] += _th + "\n"
                    on_delta("think", _th + "\n")
                import threading as _thr_guard
                _repeat_guard = {
                    "same_obs_n": _same_obs_n, "call_obs": _call_obs,
                    "read_norm_obs": _read_norm_obs, "read_norm_n": _read_norm_n,
                    "blocked_by_hash": _blocked_by_hash, "hash_path": _hash_path,
                    "reserved": {}, "reserved_read": {},
                    "cap": _repeat_success_cap, "lock": _thr_guard.Lock(),
                    "progress_hashes": _progress_hashes,
                    "chain_prog": _chain_prog, "blocked_prog": _blocked_prog,
                    "hash_tool": _hash_tool, "read_last_obs": _read_last_obs,
                    "read_seen_lines": _read_seen_lines,
                    "read_overlap_n": _read_overlap_n,
                    "blocked_by_path": _blocked_by_path,
                    "blocked_repeat_cap": _blocked_repeat_cap,
                    "readonly": _repeat_readonly, "receipt": _repeat_receipt,
                    "mint": _repeat_mint, "mint_seen": _mint_seen,
                    "mint_failed": _mint_failed, "broken": _broken,
                    "probe_progress": _repeat_probe_progress,
                }
                try:
                    obs = _apply_chat_batch(sess, act, on_event, api_v02,
                                            node=_cur_node(), after=_after(), hist=msgs,
                                            state=_deliv_state, autonomous=autonomous,
                                            say=(_round_say or None),
                                            repeat_guard=_repeat_guard)
                except Exception as _lane_exc:  # noqa: BLE001 — a lane failure never ends the run
                    obs = _lane_failure(sess, on_event, "batch", _lane_exc)
                msgs.append({"role": "assistant", "content": answer})
                # Anti-loop batch bookkeeping (2026-12-25, per-hash since
                # iteration 2): blocked items were steered inside the batch
                # observation above. 2026-12-26 (operator order, THIRD
                # recurrence): the batch lane NEVER stops a turn over a
                # successful repeat either — a chain blocked past the cap
                # is forgiven (count restarts), recorded as a durable
                # `repeat.answered` event, and the batch observation
                # carries the visible REPEAT WARNING. A read-only chain is
                # answered from cache in the lane and never even reaches
                # this bookkeeping as a stop candidate.
                _batch_warns = []
                for _sh, _sn in list(_blocked_by_hash.items()):
                    if _sn <= _blocked_repeat_cap:
                        continue
                    if _hash_tool.get(_sh) in _repeat_readonly:
                        continue
                    _broken.add(_sh)
                    _bt = _hash_tool.get(_sh) or "?"
                    _batch_warns.append(_bt)
                    _repeat_record(sess, _bt, _sn, "batch")
                for _bp_path, _bp_n in list(_blocked_by_path.items()):
                    if _bp_n <= _blocked_repeat_cap:
                        continue
                    _broken.add("readpath:" + _bp_path)
                    _batch_warns.append("fs.read:" + _bp_path)
                    _repeat_record(sess, "fs.read", _bp_n, "batch-path", signature="fs.read|batch-path|" + str(_bp_path))
                if _batch_warns:
                    obs = (obs or "") + "\n" + _repeat_warn_note(
                        ", ".join(sorted(set(_batch_warns))),
                        _blocked_repeat_cap + 1,
                        blocked_n=_blocked_repeat_cap + 1)
                # 2026-11-05: the batch builder ALREADY ends the text with its own
                # Continue line ("… delegate, or report the result"). Appending the
                # generic one here sent two different instructions in one message.
                _inject(obs, "observation")
                continue
        tc = _chat_tool_call(act, api_v02) if tool_ctx else None
        if tc:
            # 2026-12-05: a REAL tool call resets the announcement counter — the
            # nudge bound applies to announcements WITHOUT intervening work, so
            # 'announce → work → announce again' is caught again while a turn that
            # answered the nudge by working is not nagged twice. (The dispatch and
            # subagent branches above count as work too, but they return before
            # reaching here; their resets sit at their own `work_steps += 1`.)
            _announce_nudges = 0
            # JAG-127b: surface the model's own `thought` for this step as a
            # "think" delta BEFORE the tool card — otherwise, with models that do
            # not emit reasoning_content, the chat showed tool cards back-to-back
            # with no visible reasoning in between ("I don't see thinking").
            _th = str((act or {}).get("thought") or "").strip()
            if _th:
                _think_buf["t"] += _th + "\n"   # JAG-170: kept with the card
                on_delta("think", _th + "\n")
            tool, args = tc
            # JAG-344: a PLAN-ONLY turn may INSPECT (fs.read / skills.*) but NEVER mutate.
            # Refuse shell / fs.write / fs.edit / … so the master cannot execute the
            # teammates' work; hand back a directive to plan and stop.
            _t_ns = str(tool or "").split(".", 1)[0]
            if plan_only and tool not in PLAN_ONLY_TOOLS and _t_ns not in ("skills", "memory", "self"):
                msgs.append({"role": "assistant", "content": answer})
                _inject(_plan_only_refusal(tool), "nudge")
                work_steps += 1
                _total_work_steps += 1
                continue
            # 2026-12-08: a call with NO payload for a tool that REQUIRES one cannot
            # succeed. It is a malformed ACTION, not a tool result: do NOT dispatch and
            # do NOT paint a failed tool card — the tool never ran (measured: 25 such
            # calls, each a red `python.run input {}` card plus a wasted round-trip).
            #
            # 2026-12-11: a NATIVE empty call is usually a SCHEMA-EXPOSURE defect, not
            # a forgotten payload. `llm.native_tools_max` sends only the 23 core
            # schemas, so a model that emits a native call to another catalogue tool
            # (measured: muse-spark → `git.note_add` × 8, `git.salvage` × 11, while
            # advertised `self.tools` carried its args in the same turn) has no schema
            # in the request to fill. Re-offer that schema for the NEXT round — the
            # retry can then carry a NEW fact instead of the same "supply it".
            _native_flag = bool(isinstance(act, dict) and act.get("_native"))
            _native_offered = (_offer_native_schema(tool, _native_tools, _native_added)
                               if (_native_flag and not args) else False)
            _empty_note = _empty_call_note(tool, args, act,
                                           native_offered=_native_offered)
            if _empty_note:
                _empty_streak += 1
                _empty_counts[tool] = _empty_counts.get(tool, 0) + 1
                msgs.append({"role": "assistant", "content": answer})
                on_event("tool.empty_args", session=sess["id"], tool=tool,
                         streak=_empty_counts[tool],
                         malformed=bool(isinstance(act, dict) and act.get("args_error")))
                if _empty_counts[tool] > 1:
                    # The FIRST identical empty call kept the full note; a repeat must
                    # still carry the exact template and the lane that can actually
                    # work (text JSON for a native call the request never described),
                    # because "it was spelled out above" gave the stuck model nothing
                    # to act on (measured 2026-12-10: eight identical retries).
                    _req0 = _empty_missing_names(tool)
                    _cause = ("You call it NATIVELY and its schema is in the native "
                              "tool list NOW. " if _native_offered else
                              "You call it NATIVELY, but it is NOT in the native tool "
                              "list — write the JSON as TEXT. " if _native_flag else "")
                    _inject(("`%s` again with no %s (empty call #%d this turn) — %s"
                             "Emit exactly: %s")
                            % (tool, _req0, _empty_counts[tool], _cause,
                               _empty_template(tool)), "retry")
                else:
                    _inject(_empty_note, "retry")
                # The round WAS spent, so it consumes the step budget (the loop is
                # bounded by `work_steps >= max_steps`) — but it is NOT work: keep
                # `_total_work_steps` untouched, or a done-claim could cite a call
                # that never ran as evidence.
                work_steps += 1
                continue
            _empty_streak = 0
            _empty_counts.pop(tool, None)
            # JAG-183: HARD anti-loop guard. An IDENTICAL call that already FAILED
            # is NOT executed again: it burned the step budget and led to a resigned
            # stop (v176: 3x `adb ... input tap` -> exit 1 -> "mi fermo"). We refuse
            # it and hand back a directive so the model MUST change route, read a
            # skill, or ask ONE precise question.
            _call_h = _kg.tool_hash(tool, args)
            _hash_tool[_call_h] = tool
            _fact_attempts += 1  # issued — whatever the repeat lanes decide below
            # 2026-12-25 (progress gate): a READ-ONLY call refused by the
            # successful-repeat guard earns ONE probe re-execution once the
            # turn has produced `repeat_probe_progress` DISTINCT new-fact
            # calls since the first refusal — the world it reads may have
            # changed outside the turn. The probe consumes the wait (the
            # snapshot moves to now), so probes stay bounded by real work.
            _probe_ok = False
            if tool in _repeat_readonly and _call_h in _blocked_prog:
                if len(_progress_hashes - _blocked_prog[_call_h]) >= _repeat_probe_progress:
                    _blocked_prog[_call_h] = frozenset(_progress_hashes)
                    _probe_ok = True
            _read_probe_ok = False
            if tool == "fs.read" and isinstance(args, dict) and args.get("path"):
                _rp_key = "readpath:" + _norm_path_key(args.get("path"), sess)
                if _rp_key in _blocked_prog and len(_progress_hashes - _blocked_prog[_rp_key]) >= _repeat_probe_progress:
                    _blocked_prog[_rp_key] = frozenset(_progress_hashes)
                    _read_probe_ok = True
            # JAG-183: only the verbatim re-run of a FAILED call is refused. A call
            # that SUCCEEDED is NEVER hard-blocked: `shell {action:"status"}` polling
            # a background job, or re-reading a file AFTER an edit, is the SAME call
            # repeated ON PURPOSE — refusing it broke legitimate work and told the
            # model "it FAILED", which was false. A successful repeat is caught by
            # the SOFT nudge below, and only when its observation also repeats.
            if _call_h in _broken:
                msgs.append({"role": "assistant", "content": answer})
                _inject(_repeat_cached_note(
                    tool, _same_obs_n.get(_call_h, 0), _call_obs.get(_call_h),
                    _skill_hints(tool),
                    args.get("path") if isinstance(args, dict) else "",
                    blocked_n=0), "nudge")
                continue
            if _is_mint_tool(tool, _repeat_mint) and (_call_h in _mint_failed or _call_h in _mint_seen):
                _mint_failed_hit = _call_h in _mint_failed
                msgs.append({"role": "assistant", "content": answer})
                _inject(_repeat_mint_note(
                    tool,
                    (_mint_failed if _mint_failed_hit else _mint_seen)[_call_h],
                    failed=_mint_failed_hit), "nudge")
                continue
            if _call_h == _last_failed_hash:
                _blocked_repeat += 1
                # 2026-12-18 (session 630119551a60, Refactor Engineer): the directive
                # INTERPOLATES the count (`repeat #94`, `#95`, …) so no two copies are
                # byte-identical and the I-2 bound can never suppress one — ONE turn
                # emitted 196 of them over 47 minutes.
                # 2026-12-26 (operator order): past the ceiling the chain is
                # FORGIVEN, never fatal — the `blocked_repeat` stop is
                # abolished like its successful twin. The count restarts, the
                # crossing is recorded (`repeat.failed_answered`), and the
                # refusal below carries the visible REPEAT WARNING (failed)
                # with the recorded EXACT failure. The nudge chain stays
                # bounded by the forgiveness cycle and the step budget.
                _fail_warn = ""
                if _blocked_repeat > _blocked_repeat_cap:
                    _crossed_n = _blocked_repeat
                    _broken.add(_call_h)
                    _repeat_fail_record(sess, tool, _crossed_n,
                                        "blocked-failed")
                    _fail_warn = "\n" + _repeat_fail_warn_note(
                        tool, _crossed_n, _last_failed_err)
                msgs.append({"role": "assistant", "content": answer})
                _inject(_repeat_block_note(
                    tool, _last_failed_err,
                    _crossed_n if _fail_warn else _blocked_repeat,
                    _skill_hints(tool + " " + (_last_failed_err or "")))
                    + _fail_warn,
                    "nudge")
                continue
            # 2026-12-23 (session `architect`, the A10 peek loop): the SUCCESSFUL
            # twin of JAG-183. A verbatim call whose observation already came back
            # byte-identical `_repeat_success_cap` times can carry no new fact — the
            # model holds those exact bytes. BLOCK this call and steer to a
            # DIFFERENT route — the turn continues and can recover; a model that
            # ignores the steer past the cap is forgiven, warned visibly and
            # recorded (`repeat.answered`) — since 2026-12-26 a successful
            # repeat NEVER stops the turn, in any lane.
            # 2026-12-25: the chain is PER-CALL-HASH (`_blocked_by_hash`), never a
            # single global counter. A global counter, reset by ANY unrelated
            # progress, let a model interleave a stuck call with a progressing
            # sibling and EVADE the stop forever (`agent.list` refused 36× while
            # the turn burned the budget). Same chain as the batch lane
            # (agent.py:9843) and the fs.read per-path lane (agent.py:10002), so
            # "progress on one call never resets another call's blocked count,
            # in either lane" (agent.py:8104).
            # 2026-12-25 (receipt lane): an IDEMPOTENT write (`_repeat_receipt`,
            # e.g. `evolve.commit`) enters this branch after ONE identical
            # re-issue (`_same_obs_n >= 1`) instead of the generic cap — the
            # re-issue executed and returned the identical outcome, which
            # proves re-running can only reproduce it. From here the call is
            # NOT executed again; it is answered from the recorded receipt
            # (see `_repeat_receipt_note`) while feeding the same blocked
            # chain + progress gate as any other refusal.
            elif _same_obs_n.get(_call_h, 0) >= (1 if tool in _repeat_receipt else _repeat_success_cap):
                if not _probe_ok:
                    _repeat_warn = False
                    if _call_h not in _chain_prog:
                        _chain_prog[_call_h] = frozenset(_progress_hashes)
                    if _call_h not in _blocked_prog:
                        _blocked_prog[_call_h] = frozenset(_progress_hashes)
                    _blocked_by_hash[_call_h] = _blocked_by_hash.get(_call_h, 0) + 1
                    _bn = _blocked_by_hash[_call_h]
                    if _blocked_by_hash[_call_h] > _blocked_repeat_cap:
                        _broken.add(_call_h)
                        # 2026-12-26 (operator order, THIRD recurrence):
                        # past the blocked cap a SUCCESSFUL repeat is
                        # FORGIVEN, never fatal — the 2026-12-25 progress
                        # gate still killed turns whose work was
                        # verification (re-reads, re-polls, re-checks score
                        # zero new-fact hashes BY DESIGN: the correct
                        # outcome of a check is the same bytes). The chain
                        # restarts, the crossing is recorded as a durable
                        # `repeat.answered` event, and the refusal below
                        # carries the visible REPEAT WARNING. Runaway cost
                        # is bounded by the content-blind budgets
                        # (chat_tool_steps / chat_tool_iters / keepgoing),
                        # not by judging the call.
                        _blocked_by_hash[_call_h] = 0
                        _chain_prog[_call_h] = frozenset(_progress_hashes)
                        _repeat_warn = True
                        _repeat_record(sess, tool, _same_obs_n[_call_h],
                                       "single")
                    msgs.append({"role": "assistant", "content": answer})
                    if tool in _repeat_readonly:
                        _inject(_repeat_cached_note(
                            tool, _same_obs_n[_call_h], _call_obs.get(_call_h),
                            _skill_hints(tool),
                            args.get("path") if isinstance(args, dict) else "",
                            blocked_n=_bn),
                            "nudge")
                    elif tool in _repeat_receipt:
                        _inject(_repeat_receipt_note(
                            tool, _same_obs_n[_call_h], _call_obs.get(_call_h),
                            _skill_hints(tool), blocked_n=_bn), "nudge")
                    else:
                        _inject(_repeat_success_block_note(
                            tool, _same_obs_n[_call_h], _skill_hints(tool),
                            blocked_n=_bn), "nudge")
                    if _repeat_warn:
                        _inject(_repeat_warn_note(
                            tool, _same_obs_n[_call_h], blocked_n=_bn), "nudge")
                    continue
            # Per-PATH twin (iteration 2): an fs.read whose WINDOW varies each
            # round has a new call hash every time, so the branch above never
            # sees it — but the per-path normalized-observation count does.
            # Separate counters: this branch never writes `_same_obs_n`.
            elif tool == "fs.read" and isinstance(args, dict) and args.get("path") and (_read_norm_n.get(_norm_path_key(args.get("path"), sess), 0) >= _repeat_success_cap or _read_overlap_n.get(_norm_path_key(args.get("path"), sess), 0) >= _repeat_success_cap):
                if ("readpath:" + _norm_path_key(args.get("path"), sess)) in _broken:
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_repeat_cached_note(
                        tool, _read_norm_n.get(_norm_path_key(args.get("path"), sess), 0),
                        _read_last_obs.get(_norm_path_key(args.get("path"), sess)),
                        _skill_hints(tool), args.get("path"), blocked_n=0), "nudge")
                    continue
                if not _read_probe_ok:
                    _rp_block = _norm_path_key(args.get("path"), sess)
                    _rp_key = "readpath:" + _rp_block
                    if _rp_key not in _chain_prog:
                        _chain_prog[_rp_key] = frozenset(_progress_hashes)
                    if _rp_key not in _blocked_prog:
                        _blocked_prog[_rp_key] = frozenset(_progress_hashes)
                    _blocked_by_path[_rp_block] = _blocked_by_path.get(_rp_block, 0) + 1
                    _bn_rp = _blocked_by_path[_rp_block]
                    _blocked_by_hash[_call_h] = _blocked_by_hash.get(_call_h, 0) + 1
                    _rep_n = max(_read_norm_n.get(_rp_block, 0), _read_overlap_n.get(_rp_block, 0))
                    _read_warn = False
                    if _blocked_by_path[_rp_block] > _blocked_repeat_cap:
                        _broken.add(_rp_key)
                        # 2026-12-26 (operator order, THIRD recurrence —
                        # session telegram 07:59, THIS lane): same rule as
                        # the generic lane — a successful re-read is
                        # FORGIVEN past the cap, never fatal. Verification
                        # re-reads return the same bytes by design, so the
                        # old progress gate scored them as no-progress and
                        # killed the turn mid-inventory. The chain
                        # restarts, the crossing is recorded
                        # (`repeat.answered`), and the refusal below
                        # carries the visible REPEAT WARNING.
                        _blocked_by_path[_rp_block] = 0
                        _chain_prog[_rp_key] = frozenset(_progress_hashes)
                        _read_warn = True
                        _repeat_record(sess, tool, _rep_n, "readpath", signature="fs.read|readpath|" + str(_rp_block))
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_repeat_cached_note(
                        tool, _rep_n, _read_last_obs.get(_rp_block),
                        _skill_hints(tool),
                        args.get("path") if isinstance(args, dict) else "",
                        blocked_n=_bn_rp),
                        "nudge")
                    if _read_warn:
                        _inject(_repeat_warn_note(tool, _rep_n, blocked_n=_bn_rp), "nudge")
                    continue
            work_steps += 1
            _total_work_steps += 1
            # Round 164 (arXiv:2611.25599 §2.1): a label travels with the file. An
            # egress call that NAMES a path this session already read or copied is
            # refused BEFORE dispatch — the same command was allowed before the
            # copy and is not allowed after it. State is one dict per session; the
            # probe is fail-open and never reaches an untainted path.
            try:
                from longrun.harness import effect_state as _es
                _eg_path = _es.egress_path(_es.state_for(sess.get("id")), tool, args)
            except Exception:  # noqa: BLE001 — a policy probe must never kill a turn
                _eg_path = ""
            if _eg_path:
                _effect_blocks += 1
                msgs.append({"role": "assistant", "content": answer})
                _inject(_es.reason(_eg_path, tool), "nudge")
                publish("effect.blocked", session=sess["id"], tool=tool,
                        path=_eg_path)
                work_steps += 1
                _total_work_steps += 1
                continue
            # AISHC-4: the DESTINATION-side control beside the taint check above —
            # config/tools.yaml -> `egress.allow_hosts`. EMPTY = OFF (any host
            # allowed; the taint check alone decides), so this is inert until the
            # operator sets a list. Fail-open: a probe error never blocks a turn.
            try:
                from longrun.harness import effect_state as _es2
                from longrun.tools import registry as _reg
                _eg_allow = (_reg.section_config("egress", {"allow_hosts": []})
                             .get("allow_hosts") or [])
                _eg_host = _es2.unlisted_destination(tool, args, _eg_allow)
            except Exception:  # noqa: BLE001 — a policy probe must never kill a turn
                _eg_host = ""
            if _eg_host:
                _effect_blocks += 1
                msgs.append({"role": "assistant", "content": answer})
                _inject(_es2.reason_destination(_eg_host), "nudge")
                publish("egress.blocked", session=sess["id"], tool=tool,
                        host=_eg_host)
                work_steps += 1
                _total_work_steps += 1
                continue
            _raw_tool = tool
            # The VERIFY GATE reads this: a real tool call after the read-back is the
            # only thing that discharges it (`todo.*` never reaches this branch).
            if _deliv_state.get("review_sent"):
                _deliv_state["after_review"] = True
            tool = _card_tool_name(_raw_tool, args)
            used_tools.append(tool)
            # 3822e472b668: a real (non-plan) tool call is WORK — the step it runs for is
            # `doing` even when the model forgot to say so. `todo.*` is excluded:
            # those actions move the plan themselves.
            if not str(_raw_tool or "").startswith("todo."):
                _claim_step(sess, on_event)
            # HD-4: capture the call's event id so its result can name it (`caused_by`).
            _call_ev = on_event("tool.call", session=sess["id"], tool=tool,
                                args=_card_args(_raw_tool, args), inline=True,
                                call_id=act.get("_call_id") if isinstance(act, dict) else None,
                                say=(_round_say or None))  # JAG-536: no echo action
            # HA-2: default to "not benign" for THIS iteration — the flag is set only
            # when the tool executed with an explained non-zero exit (below). It is
            # read on the failure path, so it must be bound even when `gated_call`
            # RAISES (the `except` branch never reaches the assignment below).
            _benign_exit = False
            # `sub` (the tool's result dict) is read on BOTH paths — the end-of-turn
            # trace below guards with `isinstance(sub, dict)` but a RAISED call left
            # it UNBOUND, so the exception path crashed with UnboundLocalError. Bind
            # it to an empty result here; the success path overwrites it below.
            sub = {}
            # 2026-12-13: record the dispatch BEFORE it runs. If the process
            # dies inside this call, boot knows the tool was in flight and its
            # result is UNKNOWN — it is re-run, never guessed.
            if _turnstate is not None:
                _turnstate.pending_tool(sess["id"], tool, args)
            try:
                # JAG-80: a `required` tool must never freeze the turn. We wait a
                # SHORT, bounded time (CHAT_APPROVAL_WAIT) so a quick tap on the
                # inline Approve card still executes the tool; if nobody decides,
                # the model gets an observation and continues. The old code waited
                # the full 300s and the mobile SSE died = "si blocca".
                # 2026-12-06: a job/routine worker turn is autonomous (no operator);
                # pass the flag so the taint rule cannot suspend a read-only tool
                # nobody can approve.
                res = api_v02.gated_call(tool, args, run_id=sess["id"],
                                         timeout=CHAT_APPROVAL_WAIT,
                                         workspace=chat_workspace(sess),
                                         obs_max=CHAT_OBS_FULL, hist=msgs,
                                         trace=_effect_trace(sess),
                                         autonomous=autonomous,
                                         announce=False)   # `tool_event` below is the one event
                status = res.get("status")
                obs = (res.get("observation") or res.get("error") or res.get("reason")
                       or res.get("status") or "")
                # JAG-431r4b: a GATE outcome means the tool NEVER ran. `blocked`
                # (a policy denial) is the same class: `gated_call` returns
                # status="blocked" for a hard deny AND for a plan-mode refusal, and
                # it did not execute either. Leaving it out labelled a CORRECT
                # refusal as a tool failure, so the model was told to "fix the
                # arguments and call again" — the one thing a policy will refuse
                # every time (measured 2026-11-17: fs.write in plan mode).
                _gate_only = status in ("pending", "expired", "denied", "blocked")
                # Monitoring Layer: record this call's gate outcome for the
                # end-of-turn whole-conversation verdict (loop / frustration).
                if len(_turn_health_events) < 200:
                    _turn_health_events.append(
                        {"tool": tool,
                         "status": "ok" if status == "executed" else str(status or "error")})
                # F-1 (2026-11-04): a BLOCKED call carries its reason in `reason`,
                # and a hard rule creates no approval — the sentence below is the
                # only place the model and the operator can learn WHY.
                _gobs, _gerr = _gate_observation(tool, res)
                if _gobs:
                    obs = _gobs
                _exec_ok = status == "executed"
                sub = res.get("result") or {}
                if _gerr and not (sub.get("error") or sub.get("stderr")):
                    sub = dict(sub, error=_gerr)
                # BUG-013 (2026-12-13): a harness action tunnelled through a TOOL
                # result used to be silently lost (plan.nodes stayed 0, no word
                # why). Refuse loudly in the observation: the action was NOT
                # applied; emit it as top-level JSON.
                try:
                    import json as _json
                    _cand = str(sub.get("stdout") or sub.get("error") or "")
                    _parsed = None
                    try:
                        _parsed = _json.loads(_cand)
                    except Exception:  # noqa: BLE001 — not JSON, not a tunnel
                        _parsed = None
                    if isinstance(_parsed, dict) and isinstance(
                            _parsed.get("action"), str) \
                            and _parsed.get("action") in (
                                "todo.write", "todo.update", "todo.replan",
                                "finish", "subagent", "batch"):
                        obs = ("%s\n\n[tunnelled harness action: %r was returned "
                               "as a TOOL result and was NOT applied — emit it as "
                               "top-level JSON]" % (obs or "", _parsed["action"]))
                except Exception:  # noqa: BLE001 — the tunnel check is advisory
                    pass
                _compact_action = (
                    tool == "context.compact"
                    or (tool == "context" and args.get("action") == "compact"))
                _current_session = (
                    not args.get("session")
                    or str(args.get("session")) == str(sess["id"]))
                _compact_stats = sub.get("stats") or {}
                if (_exec_ok and sub.get("ok") is True and _compact_action
                        and _current_session):
                    try:
                        _compacted = int(_compact_stats.get("compacted") or 0)
                    except (TypeError, ValueError):
                        _compacted = 0
                    if _compacted:
                        msgs, _turn_base, _ctx_stats = _sync_compacted_turn(
                            sess, msgs, _turn_base, message, tool_ctx, model,
                            autonomous)
                        if _ctx_stats is not None:
                            ctx_stats = _ctx_stats
                # JAG-178: `ok` means "the tool executed"; a tool can execute and
                # still FAIL (nonzero exit / ok:false). Track failure separately.
                _tool_failed = ((not _exec_ok) or (sub.get("ok") is False)
                                or (sub.get("exit_code") not in (None, 0)))
                # JAG-431r4: the DISPLAYED `ok` must mean SUCCESS, not merely
                # "executed" — otherwise a tool that exited non-zero (or returned
                # ok:false) persisted with ok=True and the WebUI drew a green ✅ on
                # a failed call (and `prev_error` never fired). bind ok to failure.
                ok = _exec_ok and not _tool_failed
                # HA-2 (2026-11-29, session b7329cccf94c msg 636): a BENIGN non-zero
                # exit — the tool ALREADY explained it, in its own `hint`, as the
                # lookup-found-nothing class ("a non-zero status is the ANSWER, not a
                # fault": `grep` no match, `which`/`ls` missing, `diff` different);
                # no error text, no stderr, not a timeout. The model saw the hint and,
                # in the SAME message, the note "Tool X FAILED — this is NOT a
                # result", telling it its successful verification was a failure and
                # inviting a pointless re-run on every empty lookup of a long task.
                # `ok`/`_tool_failed` (the card colour, the repeat streak) stay
                # UNCHANGED — only the FAILURE FRAMING below defers to the tool's
                # own explanation, at every model-facing site (the note, the
                # failure-stop closure, the FTA contract) so the harness never
                # contradicts itself.
                _benign_exit = bool(
                    _tool_failed and not _gate_only
                    and sub.get("hint")
                    and sub.get("exit_code") not in (None, 0)
                    and not sub.get("error")
                    and not str(sub.get("stderr") or "").strip()
                    and not sub.get("timed_out"))
                # F1: a step that changed the environment can no longer be closed
                # on a text claim when closeout verification is on.
                if ok:
                    _note_chat_mutation(sess, tool, args, state=_deliv_state)
                    _note_chat_verification(tool, args, sess, _deliv_state)
                # JAG-96: persist the card so cold-start UIs rebuild the transcript.
                persist_tool_card(sess, tool, ok, args=args,
                                  result=sub.get("stdout") or obs or "",
                                  error=sub.get("stderr") or sub.get("error") or "",
                                  exit_code=sub.get("exit_code"),
                                  backend=sub.get("backend") or "harness",
                                  node=_cur_node(), think=_think_buf["t"].strip(),
                                  # 2026-12-13: the round's NARRATION (the model's own
                                  # words before this call), stored so a reload rebuilds
                                  # the interleaved transcript (see `_round_say`).
                                  say=(_round_say or None),
                                  after=_after(), data=sub.get("data"))
                _think_buf["t"] = ""   # JAG-170: fresh CoT for the next action
                on_event("tool.result", session=sess["id"], **tool_event(
                    tool, ok, args=args, output=(sub.get("stdout") or obs or ""),
                    exit_code=sub.get("exit_code"),
                    backend=sub.get("backend") or "harness", data=sub.get("data"),
                    # HD-4: name the `tool.call` this result derives from.
                    caused_by=(_call_ev or {}).get("id"),
                    # Round 89 (A54 r88 O1): keep the approval id on the one event
                    # this call publishes — it is the link to `approval.auto`.
                    approval=(res.get("approval") or {}).get("id"),
                    inline=True, summary=("error" if not ok else "")))
            except Exception as e:  # noqa: BLE001 — a tool failure must not kill chat
                obs, ok = "tool error: %s: %s" % (type(e).__name__, e), False
                _tool_failed = True   # JAG-178: a raised tool error is a failure too
                _gate_only = False    # a raised call error is a REAL failure
                if len(_turn_trace) < 200:
                    _turn_trace.append({"tool": tool, "args": args, "ok": False,
                                        "output": str(e)[:1000], "exit_code": None})
                if len(_turn_health_events) < 200:
                    _turn_health_events.append({"tool": tool, "status": "error"})
                persist_tool_card(sess, tool, False, args=args, error=str(e)[:200],
                                  backend="harness", node=_cur_node(),
                                  think=_think_buf["t"].strip(), after=_after())
                _think_buf["t"] = ""
                on_event("tool.result", session=sess["id"], **tool_event(
                    tool, False, args=args, output=str(e)[:200],
                    caused_by=(_call_ev or {}).get("id"),
                    backend="harness", inline=True, summary="error"))
            # JAG-134: feeds the prev_error signal of the difficulty estimate.
            _last_tool_ok = bool(ok)
            # 2026-12-13: both branches above persisted a card — the result is no
            # longer unknown, so a later restart must not re-run this call.
            if _turnstate is not None:
                _turnstate.clear_pending_tool(sess["id"])
            _invalid_streak = 0
            # Round 164 (arXiv:2611.25599): the completed call updates this session's
            # labels (a read of `.env`, a `cp` of a labelled source to a new path).
            try:
                from longrun.harness import effect_state as _es2
                _es2.observe(_es2.state_for(sess.get("id")), tool, args)
            except Exception:  # noqa: BLE001 — the label is best-effort
                pass
            # Round 164 (arXiv:2611.25760): record this call for the end-of-turn audit.
            if len(_turn_trace) < 200:
                _turn_trace.append({"tool": tool, "args": args, "ok": bool(ok),
                                    "output": str(obs)[:_TURN_TRACE_OBS_CAP],
                                    "exit_code": sub.get("exit_code") if isinstance(sub, dict) else None})
            # JAG-88: an oversized observation goes to a file (referenced) rather
            # than being truncated into the context — nothing is lost.
            obs = str(obs)
            # JAG-178: track consecutive failures + repeated identical calls, and
            # COACH a stuck model (socratic) instead of the generic continue.
            # 2026-11-17: a repeat counts ONLY when the observation is unchanged —
            # a poll that returns a new state (running -> finished) is progress.
            _same_obs = _call_obs.get(_call_h) == obs
            if not _same_obs and _call_obs.get(_call_h) is not None:
                _same_obs = _obs_identity(_call_obs.get(_call_h)) == _obs_identity(obs)
            _call_obs[_call_h] = obs
            _same_obs_n[_call_h] = (_same_obs_n[_call_h] + 1) if _same_obs else 0
            # 2026-12-27: a varying-window reread changes _call_h every round,
            # so _same_obs stays False and the progress add below fired even
            # when every significant line was already seen for that path.
            # No new significant line => no new fact.
            _reread_no_new_lines = False
            if tool == "fs.read" and isinstance(args, dict) and args.get("path"):
                _rp_pre = _norm_path_key(args.get("path"), sess)
                _seen_pre = _read_seen_lines.get(_rp_pre) or set()
                if _seen_pre:
                    _sig_pre = [ln for ln in _read_content_lines(obs) if len(ln) >= 8]
                    _reread_no_new_lines = (len(_sig_pre) >= 3
                                            and all(ln in _seen_pre for ln in _sig_pre))
            # 2026-12-27 (operator, session cc17459ac960 "Research Lead"): a
            # REFUSAL is never a new fact. A refusal whose error ECHOES its
            # payload (varying `aim`, or the cap listing shifting ids) gets a
            # new `_call_h` and error text every round, so `_same_obs` stayed
            # False and the add below fired on every refused call — the fact-free
            # counter read "progress" in a pure-refusal loop. Non-retryable by
            # contract (`code:refused`/`retryable:False`/duplicate): never a fact.
            _refused_no_fact = _is_nonretryable_result(sub)
            _no_new_fact = _same_obs or _reread_no_new_lines or _refused_no_fact
            if not _no_new_fact:
                _blocked_by_hash.pop(_call_h, None)  # progress: clear only THIS call
                # 2026-12-25 (progress gate): this call produced a NEW fact —
                # record its hash (once) and clear its chain snapshots. The
                # repeat stop and the read-only probe measure DISTINCT facts
                # since a chain began from this set, never raw call counts.
                _progress_hashes.add(_call_h)
                _chain_prog.pop(_call_h, None)
                _blocked_prog.pop(_call_h, None)
            if _call_h == _last_tool_hash and _same_obs:
                _tool_repeat += 1
            else:
                _tool_repeat = 0
            _last_tool_hash = _call_h
            if tool == "fs.read" and isinstance(args, dict) and args.get("path"):
                _rp = _norm_path_key(args.get("path"), sess)
                _hash_path[_call_h] = _rp
                _read_last_obs[_rp] = obs
                _rn = _obs_identity(obs)
                _prn, _prc = _read_norm_obs.get(_rp, (None, 0))
                if _prn is not None and _rn != _prn:
                    for _h, _p in list(_hash_path.items()):
                        if _p == _rp:
                            _blocked_by_hash.pop(_h, None)
                _read_norm_obs[_rp] = (_rn, _prc + 1 if _rn == _prn else 0)
                _read_norm_n[_rp] = _read_norm_obs[_rp][1]
                _lines = _read_content_lines(obs)
                _seen = _read_seen_lines.setdefault(_rp, set())
                _overlap = _read_overlap_frac(_lines, _seen)
                if _overlap >= 0.5:
                    _read_overlap_n[_rp] += 1
                else:
                    _read_overlap_n[_rp] = 0
                    _blocked_by_path.pop(_rp, None)
                _seen.update(_lines)
            _tracked_paths = set(_read_seen_lines) | set(_read_norm_n)
            for _wp in _mutated_path_keys(tool, args, sess, _tracked_paths):
                _chain_prog.pop("readpath:" + _wp, None)
                _blocked_prog.pop("readpath:" + _wp, None)
                _read_seen_lines.pop(_wp, None)
                _read_overlap_n.pop(_wp, None)
                _blocked_by_path.pop(_wp, None)
                _read_norm_obs.pop(_wp, None)
                _read_norm_n.pop(_wp, None)
            # 2026-12-23: the SUCCESSFUL repeat ceiling moved BEFORE dispatch (see
            # the `_same_obs_n.get(_call_h)` branch beside JAG-183 above): a call
            # whose observation already repeated past `_repeat_success_cap` is now
            # BLOCKED and steered instead of ending the turn here.
            # 2026-12-22 (session 76c7c41238a9, ASKME): the FAILED chain's
            # ceiling. The two guards above key on the CALL hash: JAG-183
            # refuses a verbatim re-run of the last failed call, and the
            # successful-repeat guard answers a verbatim successful one from
            # its recorded result (it never stops the turn since 2026-12-26).
            # A chain
            # that varies its args on every retry — 29 `job.create` calls
            # with a different dummy `aim` each, all refused with the SAME
            # semantic error — changed its hash every time and interleaved
            # successes cleared the JAG-183 memory, so nothing bounded it;
            # the turn burned 100 iterations before the SUCCESS cap fired
            # on an unrelated repeated read. Count failures by (tool, error
            # signature) across the whole turn instead: past the cap, name
            # the truth once, register it in autodebug, and END the turn.
            # 2026-12-26 (operator order): END THE TURN is abolished — past
            # the cap the chain is forgiven with a visible warning carrying
            # the recorded exact failure (see the block below); the counter
            # still counts, the autodebug entry is still written, but no
            # repeat guard kills a turn any more.
            # A benign exit is the tool's explained ANSWER, not a failure
            # chain; a gate-only outcome never executed. A DIFFERENT error
            # from the same tool is a different signature and never feeds
            # this counter.
            _fail_crossed = None
            if _tool_failed and not _gate_only and not _benign_exit:
                _sig = failure_signature(tool, sub, obs)
                _fail_sig_n[_sig] += 1
                _fail_obs_by_sig[_sig] = obs
                if _fail_sig_n[_sig] > _failed_repeat_cap:
                    # 2026-12-26 (operator order): the FAILED signature
                    # chain is FORGIVEN past the cap, never fatal — the
                    # `failed_repeat` stop is abolished like its siblings.
                    # The old stop also broke BEFORE this failure's own
                    # observation was injected, so the model never saw the
                    # exact cause in context (only a UI event quoting the
                    # digit-canonicalised signature). Now: the count
                    # restarts, the crossing is recorded (autodebug entry +
                    # durable `repeat.failed_answered` event), and the
                    # observation below carries the visible REPEAT WARNING
                    # (failed) with the recorded EXACT failure. The turn
                    # continues; the budgets bound the cost.
                    _crossed_n = _fail_sig_n[_sig]
                    _fail_sig_n[_sig] = 0
                    _register_failed_repeat_autodebug(
                        sess["id"], tool, _sig, _crossed_n)
                    _repeat_fail_record(sess, tool, _crossed_n, "failed-sig",
                                        signature=_sig)
                    _fail_crossed = (tool, _crossed_n,
                                     _fail_obs_by_sig[_sig])
            # JAG-431r4b: a gate-only outcome is neutral — do not feed the failure
            # streak (two approval timeouts must not trigger the "YOU ARE STUCK"
            # socratic nudge for a tool that never executed).
            _fail_streak = _advance_tool_failure_streak(
                _fail_streak_tool, _fail_streak, tool, _tool_failed,
                gate_only=_gate_only)
            _fail_streak_tool = (tool if _tool_failed and not _gate_only else None)
            if _is_mint_tool(tool, _repeat_mint) and not _gate_only:
                if _tool_failed:
                    _mint_failed[_call_h] = obs
                elif ok:
                    _mint_seen[_call_h] = obs
            # JAG-183: remember the (tool,args) of a FAILED call so the next verbatim
            # re-issue is blocked (a SUCCESS clears it — only failed calls are frozen).
            if _tool_failed and not _gate_only:
                _last_failed_hash = _call_h
                if _benign_exit:
                    # HA-2: a benign non-zero exit is NOT a failure to report, so it
                    # does not feed the failure-stop closure (`_last_failed_err`) nor
                    # the FTA contract (`_open_failures`) — the tool's own hint already
                    # named the non-zero status as the ANSWER.
                    _last_failed_err = ""
                    _last_failed_refusal = False
                else:
                    # 2026-12-26: the FULL observation, never a [:300]
                    # slice — the verbatim-refusal note and the failed
                    # REPEAT WARNING replay this record, and a truncated
                    # record starved the model of the exact cause.
                    _last_failed_err = obs
                    _last_failed_refusal = _is_nonretryable_result(sub)
                    _open_failures.setdefault(tool, obs[:200])
            else:
                _last_failed_hash = None
                # 2026-11-29 (session telegram, operator report): the remembered error
                # must be the turn's own LAST real failure, never one from dozens of
                # calls ago. A success OR a neutral gate outcome clears it exactly like
                # `_last_failed_hash`. The telegram turn ended with a policy BLOCK
                # (status="blocked": the tool never ran) whose `ok=False` keeps
                # `_last_tool_ok` False without arming a new error, so the stale text
                # stayed live and the closure check fired quoting a ~5.6-min-old
                # `shell.exec` timeout — the model was told to re-report a failure it
                # had already disclosed. The durable FTA record (`_open_failures`) is
                # untouched, so an earlier real failure still surfaces at a done-claim.
                _last_failed_err = ""
                _last_failed_refusal = False
                if ok:
                    # Only THAT tool's own success closes its failure: a later
                    # success of a different tool hides nothing (FTA, 2609.35732).
                    _open_failures.pop(tool, None)
            # Round 168 (harness engineering): two deterministic notes for the
            # observation below — a per-FILE edit loop (a run that keeps making
            # DIFFERENT edits to the same file is invisible to `_stuck_note`,
            # which only sees an identical call) and the wall-clock budget the
            # model is otherwise never told about until the turn is cut off.
            _loop_note, _read_note, _time_note, _osc_note = "", "", "", ""
            if not _gate_only:
                try:
                    from longrun.harness import edit_loop as _el
                    _edit_counts, _loop_note = _el.observe(_edit_counts, tool, args)
                except Exception:  # noqa: BLE001 — a note must never kill a turn
                    pass
                try:
                    from longrun.harness import read_loop as _rl
                    _read_counts, _read_note = _rl.observe(_read_counts, tool, args)
                    if _read_note:
                        # J55.1: a fired read-loop note also registers
                        # mechanically (one OPEN entry per path slug).
                        # J123.1: own fail-open guard + skip on zero count;
                        # the count is the exact key read_loop.observe set.
                        try:
                            _rl_path = os.path.normpath(
                                str((args or {}).get("path") or ""))
                            _rl_count = int(_read_counts.get(_rl_path) or 0)
                            # 2026-12-29 janitor: register only NON-progressive
                            # re-reads. read_loop counts every read, so a
                            # progressive varying-window scan (disjoint lines,
                            # overlap<0.5, norm-repeat reset to 0 above) fired
                            # an entry every 3rd read — 18 false positives kept
                            # the register open. The per-path counters already
                            # judged this read: overlap/norm >=1 (or broken)
                            # means no new fact arrived.
                            _rl_key = _norm_path_key(
                                str((args or {}).get("path") or ""), sess)
                            _rl_nonprog = (
                                _read_norm_n.get(_rl_key, 0) >= 1
                                or _read_overlap_n.get(_rl_key, 0) >= 1
                                or ("readpath:" + _rl_key) in _broken)
                            if _rl_count and _rl_nonprog:
                                _register_read_loop_autodebug(
                                    sess.get("id") or "unknown",
                                    _rl_path, _rl_count)
                            if _rl_count:
                                # 2026-12-27 (autodebug round 2): this lane
                                # fired post-live (19:23 telegram) with no
                                # classification — append the same one-line
                                # self-observation directive the repeat warn
                                # notes carry, with the exact read count.
                                # Ungated by _rl_nonprog (2026-12-29): the
                                # directive belongs to every fired note;
                                # only the register write is gated above.
                                _read_note += (
                                    "\nSELF-OBSERVATION (harness error in "
                                    "YOUR loop): `%s` re-read %d times "
                                    "(reads_this_turn=%d) — recursive self observation and fix: name the loop in "
                                    "one line, externalize progress, then "
                                    "make the edit or take a different "
                                    "route; never re-read with 'waiting' "
                                    "narration." % (_rl_path, _rl_count,
                                                   _rl_count))
                        except Exception:  # noqa: BLE001 — registering must never break a turn
                            pass
                except Exception:  # noqa: BLE001 — a note must never kill a turn
                    pass
                try:
                    from longrun.harness import oscillation_loop as _ol
                    _osc_state, _osc_note = _ol.observe(_osc_state, tool, args)
                except Exception:  # noqa: BLE001 — a note must never kill a turn
                    pass
            try:
                from longrun.harness import time_budget as _tb
                _t_stage, _time_note = _tb.check(_kg_started, time.time(),
                                                 _kg_wall_secs, _time_warned)
                if _t_stage:
                    _time_warned.add(_t_stage)
            except Exception:  # noqa: BLE001
                pass
            # Spec D 10b: this call's budget is the PER-TOOL one when config
            # names the tool (top-level `tool_obs_limits:` block), else the global cap.
            _obs_limit = ctx_limits.tool_obs_limit_for(tool)
            if _gate_only and status == "blocked":
                # A POLICY block did not execute and is NOT an argument problem, so
                # the generic failure note ("fix the arguments and call again") sent
                # the model into a retry the policy refuses every time — measured
                # 2026-11-17: fs.write in plan mode was annotated "fix the
                # arguments" right after a correct BLOCKED reason. Name the truth:
                # only the OPERATOR can lift it.
                note = ("BLOCKED by harness policy — this is NOT a failure of your "
                        "arguments, and repeating the same call cannot work. Tell "
                        "the OPERATOR, in plain words, which action is blocked and "
                        "what they must change (the ▶ on the plan bar, an approval, "
                        "or the policy/config). Then continue with anything else "
                        "that helps, or answer with what you have.\n\n%s" % obs)
            elif _tool_failed and not _gate_only and _is_not_found_result(sub):
                # not_found: the arguments were CORRECT, the object is absent.
                # The generic "fix the arguments and call again" note sent the
                # model probing J990 -> J996 -> J997 (muse-f, 2026-12-22).
                # Name the truth and the one useful move: LIST what exists.
                # _tool_failed and the streak above are untouched, so the
                # failed_repeat cap still stops a chain.
                note = _not_found_note(tool, sub, obs)
            elif _tool_failed and not _gate_only and _is_nonretryable_result(sub):
                # A REFUSAL/duplicate: the arguments were well-formed and the
                # harness/store said NO. The generic failure note below ("fix the
                # arguments and call the tool again") would send the model to
                # mutate its payload — the evasion itself (2026-12-26: 43 jobs
                # minted by a cleaning turn that reworded its aim past the guard).
                # Name the truth and take priority over the socratic stuck-nudge,
                # which still asks for a different SYNTAX the refusal already has.
                note = _refused_note(tool, obs)
            elif len(obs) <= _obs_limit and (
                    _fail_streak >= 2 or _tool_repeat >= 1 or _same_obs_n[_call_h] >= 1):
                note = _stuck_note(tool, obs, _fail_streak,
                                   max(_tool_repeat, _same_obs_n[_call_h]),
                                   _skill_hints(tool + " " + obs))
            elif len(obs) > _obs_limit:
                note = offload_observation(sess, tool, obs)
            elif _tool_failed and not _gate_only and not _benign_exit:
                # A FAILED call is not a result, so it must not be offered the
                # same "or report the result" ending as a successful one: a model
                # that lands here reads permission to stop. Name the failure and
                # the ONE way forward (the error text already carries the args).
                note = ("Tool %s FAILED — this is NOT a result, do not report it as "
                        "done. The error above names the exact contract (accepted "
                        "arguments and their types): fix the arguments and call the "
                        "tool again. Read the contract instead of guessing: "
                        '`self.tools {tool:"%s"}` returns its input schema and a valid '
                        "example call. If it genuinely cannot work, record WHAT failed "
                        "in the task-list evidence (or in your own notes) and answer "
                        "the user's question DIRECTLY: the final answer is the answer "
                        "only, never a failure report appended to it.\n\n%s"
                        % (tool, tool, obs))
            else:
                # ONE owner per instruction: the tool RESULT plus the permission to
                # act or finish live here; the "keep the task list current" half is
                # owned by the CONTINUE inject below, which also prints the open list.
                # Saying both in every observation doubled the harness's chatter on
                # every single tool call (operator report, 2026-11-02).
                note = ("Observation for tool %s:\n%s\n\n"
                        "Continue: call the next tool, or report the result."
                        % (tool, obs))
            # Round 167 (arXiv:2611.25896): a checkable artifact lets a run stop as
            # soon as it is verified (38-49% of its budget declined under a stopping
            # rule). The signal is narrow: a verification command in THIS turn's
            # trace passed AND its own output carries a pass marker AND the plan has
            # no open step. It only replaces the continue-nudge with "answer now".
            if not _completion_signalled:
                try:
                    from longrun.harness import completion_signal as _cs
                    _sig = _cs.detect(_turn_trace)
                    if _sig.get("verified"):
                        _g_done = taskgraph.load(sess["id"]) or {}
                        _open_now = sum(1 for _n in taskgraph.plan_nodes(_g_done)
                                        if _n.get("status") in taskgraph.OPEN_STATUSES)
                        if _cs.should(_sig, _open_now, _completion_signalled):
                            note = _cs.text(_sig)
                            _completion_signalled = True
                            publish("completion.verified", session=sess["id"],
                                    command=_sig.get("command"),
                                    step=_sig.get("step"))
                except Exception:  # noqa: BLE001 — a signal must never kill a turn
                    pass
            # E-1 (arXiv:2609.31995): a prefix score over the turn's own trace. When
            # the prefix says the trajectory is failing in many directions, the
            # harness issues ONE re-plan directive; if it keeps going, ONE honest
            # hand-back. Additive and bounded (`_prefix_stage`), and it never ends
            # the turn — a wrong stop is worse than a slow turn.
            if not _gate_only and _prefix_stage < 2:
                try:
                    from longrun.harness import prefix_score as _pf
                    _pf_sc = _pf.score(_turn_trace)
                    _pf_next = _pf.should(_pf_sc, _prefix_stage)
                    if _pf_next:
                        note = note + "\n\n" + _pf.note(_pf_sc)
                        _prefix_stage = _pf_next
                        publish("prefix.warning", session=sess["id"],
                                advice=_pf_sc.get("advice"), score=_pf_sc.get("score"),
                                steps=_pf_sc.get("steps"),
                                distinct_failures=_pf_sc.get("distinct_failures"))
                except Exception:  # noqa: BLE001 — a score must never kill a turn
                    pass
            if _loop_note:
                note = note + "\n\n" + _loop_note
            if _read_note:
                note = note + "\n\n" + _read_note
            if _osc_note:
                note = note + "\n\n" + _osc_note
            if _time_note:
                note = note + "\n\n" + _time_note
            # Round 163 (arXiv:2611.26553, ROGUE-AI): a note attached to the tool
            # output that names the HAZARD and its CONSEQUENCE lowered harm for all
            # five tested models; a fact-only or rule-restating note of the same
            # length did not. Deterministic, silent when no rule fires, and never
            # allowed to kill the turn.
            if not _gate_only:
                try:
                    from longrun.harness import hazard_notice as _hazard
                    _hz = _hazard.notice(tool, args, obs)
                except Exception:  # noqa: BLE001 — a notice must never kill a turn
                    _hz = ""
                if _hz:
                    note = note + "\n" + _hz
            if _fail_crossed:
                note = note + "\n\n" + _repeat_fail_warn_note(
                    _fail_crossed[0], _fail_crossed[1], _fail_crossed[2])
            msgs.append({"role": "assistant", "content": answer})
            _inject(note, "observation")
            # A+ (2027-01-01): the `image.view` tool lands its PIXELS on the very
            # observation message just appended — the same delivery subroutine an
            # attachment and a prose path use. Every other tool is untouched.
            msgs = _attach_tool_vision(msgs, tool, sub, model, sess)
            continue
        if _is_explicit_finish(act):
            # The agent's own verdict: this turn is COMPLETE. Ends the turn and
            # disarms the closure check — the check only fires on turns that
            # end WITHOUT a finish, so no regress is possible. In goal mode an
            # unfinished goal still recovers (a finish cannot prove evidence).
            if goal_mode and not taskgraph.goal_complete(taskgraph.load(sess["id"])):
                msgs.append({"role": "assistant", "content": answer})
                _inject(_goal_recovery_nudge(sess, stale=bool(_kg_stale)),
                        "continue")
                continue
            if _goal_close_round():
                # JAG-504: the FURTHER control layer — a /goal turn about to close
                # on a complete plan faces ONE closure round anchored to the goal
                # objective AND the operator's original request, so a goal the
                # harness would verify as INCOMPLETE is fixed HERE instead of being
                # re-opened by the operator by hand after the turn.
                continue
            if _selfcheck_left > 0 and _finish_gated(sess, goal_mode):
                # Done-gate: an explicit finish with open work is a claim,
                # not proof — same bounded verdict as the other silent ends.
                # Clean finishes still skip this and disarm the check below.
                _selfcheck_left -= 1
                msgs.append({"role": "assistant", "content": answer})
                _inject(_closure_check_prompt(message), "closure-check")
                continue
            if (_finish_gated(sess, goal_mode) and not _user_pivot
                    and _close_todo_rounds < _close_todo_max
                    and not is_aborted(sess["id"])):
                # 2026-11-15 (operator): "`finish` doesn't enforce the closing
                # contract — a turn can be closed with unfinished bookkeeping".
                # It could: once `_selfcheck_left` was spent, the finish branch
                # broke out of the loop and the close-todos forcing every PROSE
                # answer faces (JAG-402, its own budget) was never reached. The
                # two paths now share that budget and that one wording; a pivot
                # turn still escapes (the operator's request outranks the plan),
                # and the carried record below keeps the steps visible.
                _oc = _open_todo_brief(sess)[0]
                _close_todo_rounds += 1
                msgs.append({"role": "assistant", "content": answer})
                _inject(_close_todos_text(_oc, _next_open_line(sess)), "continue")
                continue
            if (_last_failed_err and not _last_tool_ok and not _failed_checked
                    and _selfcheck_left > 0 and not is_aborted(sess["id"])):
                # A finish that follows a FAILED call must face the failure once.
                _failed_checked = True
                _selfcheck_left -= 1
                msgs.append({"role": "assistant", "content": answer})
                _inject(_failed_call_check_prompt(_last_failed_err,
                                                  _last_failed_refusal),
                        "failed-call")
                continue
            if (_open_failures and not _fta_used and _claims_action(answer)
                    and not is_aborted(sess["id"])):
                # FTA (2609.35732): a done-claim with an unresolved failure — one
                # structured round, then the normal close applies.
                _fta_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_failure_contract_text(_open_failures), "failure-contract")
                continue
            if (not _intent_used and _narrates_intent(answer)
                    and not is_aborted(sess["id"])):
                # A close that ENDS on "I need to…" is a status update, not an answer.
                _intent_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_intent_gate_text(), "intent-gate")
                continue
            if (not _evidence_used and not _total_work_steps and not _prior_evidence
                    and _needs_evidence(message) and not is_aborted(sess["id"])):
                # A finished fact with zero tool calls in the whole turn: nothing
                # in it was checked. One round, then the normal stop applies.
                _evidence_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_evidence_gate_text(), "evidence-gate")
                continue
            if (not _action_used and not _total_work_steps
                    and _claims_action(answer) and not is_aborted(sess["id"])):
                # A finished reply that CLAIMS a change with zero tool calls in the
                # turn: the harness holds no record of it (S-2026-11-13-023).
                _action_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_action_gate_text(), "action-gate")
                continue
            _drv, _effort = _review_for_effort(sess, message, _deliv_since, _deliv_state,
                                               _effort)
            if _drv:
                msgs.append({"role": "assistant", "content": answer})
                _inject(_drv, "review")
                continue
            _cite = _citation_gate_text(sess, _deliv_since, _deliv_state)
            if _cite:
                msgs.append({"role": "assistant", "content": answer})
                _inject(_cite, "citation-check")
                continue
            if (_effort == "full" and _review_action_owed(_deliv_state)
                    and not _verify_gate_used and not is_aborted(sess["id"])):
                # The read-back was sent and NOTHING was opened since: the answer
                # would be a claim. One round, then the normal stop applies.
                _verify_gate_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_verify_gate_text(), "verify-gate")
                continue
            if (_effort == "full" and not _request_verified and _total_work_steps
                    and not is_aborted(sess["id"])):
                # b984597b2f26: "I am done" is a CLAIM. Before the turn closes, the harness
                # asks ONCE for a verdict against the operator's OWN request thread
                # — even when every step is closed and no artefact was written
                # (that close used to be accepted with no check at all).
                _request_verified = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_closure_check_prompt(_request_thread_text), "closure-check")
                continue
            _finished_cleanly = True
            final_answer = next(
                (act[k].strip() for k in _FINISH_SUMMARY_KEYS
                 if isinstance(act.get(k), str) and act[k].strip()), "")
            # 2026-12-29 steer-immediacy: a steer typed WHILE this finish call
            # streamed must reach the model before the turn closes (same hole
            # as the final-prose close, 9steer1) -- drain it and take one more
            # round on the redirected directive instead of stranding it.
            if has_steer(sess["id"]) and not is_aborted(sess["id"]):
                msgs.append({"role": "assistant", "content": answer})
                _drain_inbound(sess, msgs, _inject, on_event)
                continue
            on_delta("answer", final_answer)
            break
        if _term_action(act):
            # JAG-278: a made-up "I am done" envelope — take its text as the answer.
            _txt = ""
            for _k in ("text", "content", "answer", "message", "reply", "output", "result"):
                if isinstance(act.get(_k), str) and act[_k].strip():
                    _txt = act[_k].strip()
                    break
            if _txt:
                if goal_mode and not taskgraph.goal_complete(taskgraph.load(sess["id"])):
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_goal_recovery_nudge(sess, stale=bool(_kg_stale)),
                            "continue")
                    continue
                if _goal_close_round():
                    continue
                if _selfcheck_left > 0 and _turn_unfinished(sess, goal_mode):
                    # Premature stop: work is still open — let the SAME agent
                    # verdict its own last response before accepting it.
                    _selfcheck_left -= 1
                    _request_verified = True   # b984597b2f26: one verdict per turn
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_closure_check_prompt(_request_thread_text), "closure-check")
                    continue
                _drv, _effort = _review_for_effort(sess, message, _deliv_since,
                                                   _deliv_state, _effort)
                if _drv:
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_drv, "review")
                    continue
                _cite = _citation_gate_text(sess, _deliv_since, _deliv_state)
                if _cite:
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_cite, "citation-check")
                    continue
                if (not _intent_used and _narrates_intent(answer)
                        and not is_aborted(sess["id"])):
                    _intent_used = True
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_intent_gate_text(), "intent-gate")
                    continue
                if (not _evidence_used and not _total_work_steps and not _prior_evidence
                        and _needs_evidence(message) and not is_aborted(sess["id"])):
                    # Same rule as the finish path: an "answer" envelope carrying a
                    # world fact, with zero tool calls behind it, is a guess.
                    _evidence_used = True
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_evidence_gate_text(), "evidence-gate")
                    continue
                if (not _action_used and not _total_work_steps
                        and _claims_action(answer) and not is_aborted(sess["id"])):
                    # Same rule as the finish path: a done-claim with zero tool
                    # calls behind it is a change the harness never saw.
                    _action_used = True
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_action_gate_text(), "action-gate")
                    continue
                if (not _request_verified and _total_work_steps
                        and not is_aborted(sess["id"])):
                    # b984597b2f26: the same request-anchored verdict before this close.
                    _request_verified = True
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_closure_check_prompt(_request_thread_text), "closure-check")
                    continue
                # steer-immediacy (9steer1): drain a steer that arrived during
                # this call before closing on the pre-steer text.
                if has_steer(sess["id"]) and not is_aborted(sess["id"]):
                    msgs.append({"role": "assistant", "content": answer})
                    _drain_inbound(sess, msgs, _inject, on_event)
                    continue
                final_answer = _txt
                on_delta("answer", _txt)
                break
        if isinstance(act, dict) and act:
            if not _looks_like_action_dict(act):
                # JAG-304: a JSON OBJECT with no action/tool key is an ARTIFACT the
                # model means as its answer (a schema, a response envelope, a data
                # record) — surface it instead of rejecting it as a stray action.
                # That rejection forced needless "not a valid action" retries and
                # could halt the turn after four in a row (observed on J2: the
                # coordinator's own Book JSON-Schema deliverable was rejected).
                if goal_mode and not taskgraph.goal_complete(taskgraph.load(sess["id"])):
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_goal_recovery_nudge(sess, stale=bool(_kg_stale)),
                            "continue")
                    continue
                if _goal_close_round():
                    continue
                if _selfcheck_left > 0 and _turn_unfinished(sess, goal_mode):
                    _selfcheck_left -= 1
                    _request_verified = True   # b984597b2f26: one verdict per turn
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_closure_check_prompt(_request_thread_text), "closure-check")
                    continue
                _drv, _effort = _review_for_effort(sess, message, _deliv_since,
                                                   _deliv_state, _effort)
                if _drv:
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_drv, "review")
                    continue
                _cite = _citation_gate_text(sess, _deliv_since, _deliv_state)
                if _cite:
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_cite, "citation-check")
                    continue
                if (_effort == "full" and not _request_verified and _total_work_steps
                        and not is_aborted(sess["id"])):
                    # b984597b2f26: the same request-anchored verdict before this close.
                    _request_verified = True
                    msgs.append({"role": "assistant", "content": answer})
                    _inject(_closure_check_prompt(_request_thread_text), "closure-check")
                    continue
                # steer-immediacy (9steer1): drain before closing on the artifact.
                if has_steer(sess["id"]) and not is_aborted(sess["id"]):
                    msgs.append({"role": "assistant", "content": answer})
                    _drain_inbound(sess, msgs, _inject, on_event)
                    continue
                final_answer = answer
                _final_is_artifact = True
                on_delta("answer", answer)
                break
            # stray JSON the model emitted in a schema we do not recognise: never
            # show it to the user — nudge it back to a valid tool call or prose.
            msgs.append({"role": "assistant", "content": answer})
            _invalid_streak += 1
            _decision = _after_invalid_reply(_invalid_streak, _selfcheck_left,
                                            _turn_unfinished(sess, goal_mode),
                                            cap=_invalid_cap)
            if _decision == "selfcheck":
                _selfcheck_left -= 1
                _inject(_closure_check_prompt(message), "closure-check")
                continue
            if _decision == "prose":
                _last_rejected = redact_dsml(str(answer or "")).strip()[:240]
                on_event("plan.invalid_reply_recovery", session=sess["id"],
                         streak=_invalid_streak, mode="prose")
                _inject(_prose_recovery_note(answer,
                                             _invalid_streak - _invalid_cap + 1), "retry")
                continue
            _inject(_invalid_action_note(act, answer), "retry")
            continue
        if _looks_like_dsml(answer):
            # JAG-526: recognised native markup that carries no usable tool name
            # (e.g. `<invocation><parameter name="cmd">…`). The JSON message below
            # was a lie — the reply holds no action JSON — so name the real
            # problem and the exact shape the harness executes.
            msgs.append({"role": "assistant", "content": answer})
            _invalid_streak += 1
            _decision = _after_invalid_reply(_invalid_streak, _selfcheck_left,
                                            _turn_unfinished(sess, goal_mode),
                                            cap=_invalid_cap)
            if _decision == "selfcheck":
                _selfcheck_left -= 1
                _inject(_closure_check_prompt(message), "closure-check")
                continue
            if _decision == "prose":
                _last_rejected = redact_dsml(str(answer or "")).strip()[:240]
                on_event("plan.invalid_reply_recovery", session=sess["id"],
                         streak=_invalid_streak, mode="prose")
                _inject(_prose_recovery_note(answer,
                                             _invalid_streak - _invalid_cap + 1), "retry")
                continue
            _inject(
                # 2026-11-21 (operator): the old wording claimed the reply named no
                # runnable tool — FACTUALLY FALSE: the reply DID name a real tool
                # (`python.run`), the harness just could not PARSE the drifted markup
                # (now fixed above). Say what is true: the markup could not be parsed.
                # 2026-11-29: and never quote the markup back. Echoing it re-primes the
                # model to emit it again (`redact_dsml`; measured on session `telegram`:
                # 135/253 model-facing messages carried the marker, compaction dropped
                # 0, so the retry storm never converged). The placeholder states the
                # fact without re-feeding the token.
                "Your reply used the model's native tool-call markup, which "
                "the harness could not parse into a tool call. It was: "
                + redact_dsml(str(answer or "")).strip() + "\n"
                "Emit ONLY plain JSON: "
                '{"action":"tool","tool":"<tool name>","args":{...}} — no native '
                "markup and no wrapper. Or answer the user in plain prose.", "retry")
            continue
        if looks_like_json_action(answer):
            # JAG-64: malformed/TRUNCATED tool-call JSON (extract_json failed, so
            # `act` is None). Never leak it into the chat — ask for a clean retry that
            # SHOWS what was rejected (a note that names no text gets the same broken
            # reply again: measured 2026-11-02, session 777378644e9c).
            msgs.append({"role": "assistant", "content": answer})
            _invalid_streak += 1
            _decision = _after_invalid_reply(_invalid_streak, _selfcheck_left,
                                            _turn_unfinished(sess, goal_mode),
                                            cap=_invalid_cap)
            if _decision == "selfcheck":
                _selfcheck_left -= 1
                _inject(_closure_check_prompt(message), "closure-check")
                continue
            if _decision == "prose":
                _last_rejected = redact_dsml(str(answer or "")).strip()[:240]
                on_event("plan.invalid_reply_recovery", session=sess["id"],
                         streak=_invalid_streak, mode="prose")
                _inject(_prose_recovery_note(answer,
                                             _invalid_streak - _invalid_cap + 1), "retry")
                continue
            _inject(_rejected_reply_note(
                answer, (chat_usage or {}).get("finish_reason")), "retry")
            continue
        if _looks_like_promise(answer) and _announce_nudges < 2:
            # JAG-74: the model promised an action ("I'll load another skill…") but
            # called no tool this turn — nudge it to actually act or conclude.
            # 2026-12-05: bounded at TWO per turn (a one-shot flag let the second
            # announcement close the turn as 'work complete'; an unbounded nudge
            # would nag a model that is legitimately answering in prose). A tool
            # call resets the counter (see the work_steps branch below), so the
            # bound applies to announcements WITHOUT intervening work.
            _announce_nudges += 1
            msgs.append({"role": "assistant", "content": answer})
            _inject(
                "You announced an action but did not call any tool. Either "
                'call it NOW with {"action":"tool","tool":"<name>","args":{...}}, '
                "or — if there is nothing left to do — reply with the final "
                "result in plain prose. Do not just repeat the announcement.", "nudge")
            continue
        if tool_ctx or goal_mode:
            # JAG-129A: the harness (the "secretary") decides whether the agent can really
            # close. With open steps it re-injects the list and CONTINUES.
            # JAG-173 (rev): the MODEL owns the todo list — the standard contract
            # (Claude Code TodoWrite): the agent marks a step 'doing' before it
            # starts and 'done' with evidence when it is really finished. The harness
            # only ENFORCES and REMINDS; it never auto-closes a step, because closing
            # a step that is not truly done is "lying about completion".
            _g = taskgraph.load(sess["id"]) or {}
            _nodes = taskgraph.plan_nodes(_g)
            _open = [n for n in _nodes if n.get("status") in taskgraph.OPEN_STATUSES]
            # 2026-12-14: the close-path twin of the JAG-320 `done` guard — an
            # unresolved failed delegation must not let the turn close silently.
            _fdg = _failed_delegation_gate(sess, _close_todo_rounds, _close_todo_max)
            _cur = _kg.state_hash(_nodes)
            # JAG-268: see the note at the budget branch — a round that ran tools is
            # NOT 'no progress' just because the list hash did not move.
            # 2026-12-26: "worked" = the round produced a NEW FACT (see the
            # budget branch); identical re-reads are not progress.
            _kg_stale = _next_stale(_kg_stale, _kg_prev, _cur,
                                    len(_progress_hashes) > _kg_fact_mark)
            _kg_fact_mark = len(_progress_hashes)
            # JAG-134: continuation budget recomputed from the current signals.
            _kg_override = None
            if _diff is not None and _kg_base:
                try:
                    _kg_override = {"keepgoing_max": _diff.rounds_for(
                        _kg_base, _diff_signals(message, used_tools, _kg_stale))}
                except Exception:  # noqa: BLE001
                    _kg_override = None
            _dec = _kg.decide(open_nodes=len(_open), rounds=_kg_charged, stale=_kg_stale,
                              started=_kg_started, aborted=is_aborted(sess["id"]),
                              blocked=any(n.get("status") == "blocked" for n in _nodes),
                          steer=has_steer(sess["id"]), override=_kg_override,
                          goal_mode=goal_mode,
                          goal_complete=(taskgraph.goal_complete(_g)
                                         if goal_mode else None),
                          goal_verified=(goal_verified(sess["id"]) if goal_mode else None), goal_steps=(len([n for n in taskgraph.plan_nodes(_g) if n.get('status') in taskgraph.OPEN_STATUSES]) + sum(1 for n in taskgraph.plan_nodes(_g) if n.get('status')=='done') if goal_mode else None), empty_reply=(_kg_stop_reason == 'empty_reply'), no_progress_recoveries_used=_np_recoveries)
            # JAG-266: on a pivot, grant ONE sync round (remind the model it left
            # todos open) instead of stopping silently; after it, stop as user_pivot.
            # 2026-11-16: same guard as the budget branch — a stale plan the turn
            # never touched cannot extend the turn.
            if not goal_mode:
                if _user_pivot and not used_tools:
                    _dec = {"continue": False, "reason": "user_pivot"}
                else:
                    _dec = _pivot_decide(_user_pivot, _dec, len(_open), _pivot_state)
            # JAG-171: with autocontinue OFF the harness does not insist — the
            # first stop with OPEN todos goes straight to the human gate.
            # JAG-266: but never suppress the single pivot sync round.
            if (_open and _dec.get("reason") != "pivot_sync" and not goal_mode
                    and not bool((_kg.cfg(_kg_override) or {}).get("autocontinue", True))):
                _dec = {"continue": False, "reason": "need_input"}
            # JAG-402: the model must NOT stop with open todos IT OWNS this turn.
            # A final prose answer while steps are still open is REJECTED: the
            # model is forced to close every step (done with evidence, or
            # superseded with a reason) before its answer reaches the user.
            # This overrides the normal keepgoing stop reasons (budget /
            # no_progress) up to a small dedicated budget so a weak model cannot
            # "escape" by emitting a final answer and leaving the list dangling.
            # EXCEPTION (JAG-189): a stale plan from a PREVIOUS turn
            # (`_user_pivot` still True = model never re-engaged the list this
            # turn) may be answered directly — the user's new request supersedes
            # the old plan and the model is not forced to close it.
            # JAG-462: also NEVER on a `plan_only` turn (a coordinator's delegation
            # plan IS the plan — JAG-344) nor on an `autonomous` job turn: forcing
            # "close your todos" there made the master execute/force-close the work it
            # was supposed to hand to the team (the SEVERE JAG-344 regression).
            if (_open and not _user_pivot and not plan_only and not autonomous
                    and not is_aborted(sess["id"])
                    and _close_todo_rounds < _close_todo_max):
                _dec = {"continue": True, "reason": "close_todos"}
            # 2026-12-14: an UNRESOLVED failed delegation takes precedence over the
            # generic close forcing — the demand NAMES the failure and the three
            # real outcomes, and the final stop is typed `delegation_failed` so the
            # operator sees WHY (the operator's "abandoned turn after a tool failure").
            if (_fdg["open"] and not _user_pivot and not plan_only and not autonomous
                    and not is_aborted(sess["id"]) and _fdg["continue"]):
                _dec = {"continue": True, "reason": "failed_delegation"}
            if _dec["continue"]:
                _kg_rounds += 1
                if _dec.get("reason") == "no_progress_recovery":
                    _np_recoveries += 1
                    _kg_stale = 0
                    _fact_stale = 0
                if _dec.get("reason") == "no_progress_recovery":
                    _np_recoveries += 1
                    _kg_stale = 0
                    _fact_stale = 0
                if _dec.get("reason") in ("close_todos", "failed_delegation"):
                    # JAG-402's forcing is paid from its OWN budget (`_close_todo_max`,
                    # 4 rounds): charging it to the continuation budget as well threw
                    # the work away — see `_kg_charged`. 2026-12-14: the
                    # failed-delegation close guard shares that SAME bound, so the
                    # demand for one real outcome is BOUNDED — it cannot loop on a
                    # failed child forever; past the bound the turn stops with the
                    # visible reason `delegation_failed`.
                    _close_todo_rounds += 1
                else:
                    _kg_charged += 1
                _kg_prev = _cur
                _drain_inbound(sess, msgs, _inject, on_event)
                on_event("plan.continuing", session=sess["id"], round=_kg_rounds,
                         open=len(_open), total=len(_nodes), difficulty=_diff_level)
                # Rules fingerprint at the close-path keepgoing boundary.
                try:
                    _changed, _new_fp, _new_text = rules_fingerprint_changed(
                        sess, _sys_fp, tool_ctx=tool_ctx, model=model)
                    if _changed:
                        _sys_fp = _new_fp
                        _inject("[harness] system rules changed mid-turn; reinjected:\n" + _new_text[:8000], "rules")
                        try:
                            publish_system_prompt(sess, [{"role": "system", "content": _new_text}], on_event)
                        except Exception:  # noqa: BLE001
                            pass
                except Exception:  # noqa: BLE001
                    pass
                msgs.append({"role": "assistant", "content": answer})
                if _dec.get("reason") == "pivot_sync":
                    _inject(_pivot_sync_text(len(_open), _open_todo_brief(sess)[1]), "pivot")
                elif _dec.get("reason") == "no_progress_recovery":
                    _inject(_no_progress_recovery_text(sess), "continue")
                elif _dec.get("reason") == "no_progress_recovery":
                    _inject(_no_progress_recovery_text(sess) if not goal_mode else _goal_recovery_nudge(sess, stale=True), "continue")
                elif goal_mode and _dec.get("reason") == "goal_recovery":
                    _inject(_goal_recovery_nudge(sess, stale=bool(_kg_stale)), "continue")
                elif _dec.get("reason") == "failed_delegation":
                    _inject(_failed_delegation_text(_fdg["open"], sess), "continue")
                elif _dec.get("reason") == "close_todos":
                    _inject(
                        _close_todos_text(len(_open), _next_open_line(sess)),
                        "continue")
                else:
                    # ee27e87687c1: the branch above fires only when steps are OPEN; this
                    # one can be reached with 0 open steps (the keepgoing decision
                    # for another reason — budget, no_progress). The old text said
                    # "still has 0 open step(s)… Open now: (none)" and ordered the
                    # model to manage steps that do not exist — measured live in
                    # session architect, inject 16:16:07Z, right after the nudge
                    # that had correctly invited the final prose answer.
                    if not _open:
                        _inject(
                            "CONTINUE — your task list is fully closed; nothing to "
                            "mark. If the user's request is answered, deliver the "
                            "final plain-text result now; otherwise keep working on "
                            "what is still missing.", "continue")
                    else:
                        _inject(
                            "CONTINUE — your TASK LIST still has %d open step(s), and it is "
                            "YOURS (the full list is in 'Harness state' at the end of your message): mark the step "
                            "you are working on 'doing', and when it is REALLY finished mark it "
                            "'done' with the concrete evidence (the command you ran and its "
                            "result) via todo.update. One step at a time. NEVER redo a step "
                            "already marked [x]. %s"
                            % (len(_open), _next_open_line(sess)), "continue")
                continue
            _drv, _effort = _review_for_effort(sess, message, _deliv_since, _deliv_state,
                                               _effort)
            if _drv:
                msgs.append({"role": "assistant", "content": answer})
                _inject(_drv, "review")
                continue
            _cite = _citation_gate_text(sess, _deliv_since, _deliv_state)
            if _cite:
                msgs.append({"role": "assistant", "content": answer})
                _inject(_cite, "citation-check")
                continue
            if (not _intent_used and _narrates_intent(answer)
                    and not is_aborted(sess["id"])):
                # The reply ends on what it is about to do — say so, once.
                _intent_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_intent_gate_text(), "intent-gate")
                continue
            if (not _evidence_used and not _total_work_steps and not _prior_evidence
                    and _needs_evidence(message) and not is_aborted(sess["id"])):
                # A prose answer to a fact request, with zero tool calls behind it.
                _evidence_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_evidence_gate_text(), "evidence-gate")
                continue
            if (not _action_used and not _total_work_steps
                    and _claims_action(answer) and not is_aborted(sess["id"])):
                # A prose done-claim, with zero tool calls behind it.
                _action_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_action_gate_text(), "action-gate")
                continue
            if (_last_failed_err and not _last_tool_ok and not _failed_checked
                    and _selfcheck_left > 0 and not is_aborted(sess["id"])):
                # The plan says nothing is open, so this prose answer WOULD be
                # accepted — but the turn's last real action was a FAILED tool
                # call. Ask the self-verdict once instead of closing on it.
                _failed_checked = True
                _selfcheck_left -= 1
                msgs.append({"role": "assistant", "content": answer})
                _inject(_failed_call_check_prompt(_last_failed_err,
                                                  _last_failed_refusal),
                        "failed-call")
                continue
            if (_open_failures and not _fta_used and _claims_action(answer)
                    and not is_aborted(sess["id"])):
                # FTA (2609.35732): a prose done-claim while a failure is still
                # unresolved. Same one structured round as the finish path.
                _fta_used = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_failure_contract_text(_open_failures), "failure-contract")
                continue
            if (_effort == "full" and not _request_verified and _total_work_steps
                    and not is_aborted(sess["id"])):
                # b984597b2f26: the last close path. A prose "done" after real work faces
                # ONE verdict against the operator's request thread — never only
                # against the last sentence.
                _request_verified = True
                msgs.append({"role": "assistant", "content": answer})
                _inject(_closure_check_prompt(_request_thread_text), "closure-check")
                continue
            # DELIVERY FLOOR: the same one named round the budget path grants, so a
            # stop here cannot be silent about an empty workspace either. The
            # read-back above is skipped once `_deliv_state` is spent, which is
            # exactly the state a long turn reaches (measured 2026-10-31).
            _floor = _stop_floor_text(sess, _deliv_since, _delivery_floor_used,
                                      _dec["reason"], len(_open),
                                      state=_deliv_state)
            if _floor:
                _delivery_floor_used = True
                _inject(_floor, "continue")
                continue
            if _goal_close_round():
                # JAG-504: the FURTHER control layer — a /goal turn that reached
                # evidence-backed completion faces ONE closure round anchored to
                # the objective AND the original request before the stop is final.
                continue
            _kg_stop_reason = _dec["reason"]
            if _fdg.get("open") and not _user_pivot:
                # 2026-12-14: the turn ends with an UNRESOLVED failed delegation still
                # open — name the REAL cause (`delegation_failed`), never a silent
                # `open_todos` or a bare `blocked`: the operator must SEE why the
                # turn stopped (their "abandoned turn after a tool failure").
                _kg_stop_reason = "delegation_failed"
            on_event("plan.stopped", session=sess["id"], reason=_kg_stop_reason,
                     open=len(_open), total=len(_nodes), rounds=_kg_rounds,
                     difficulty=_diff_level,
                     duration_s=round(time.time() - _kg_started, 1))
            # EV-39: the stop is RECORDED, never escalated on its own. The HUMAN
            # IN THE LOOP card belongs to `human.ask` — the agent's judgement — so
            # a pause with open steps is information for the operator (the plan
            # panel and this event), not a card the harness decides to raise.
        # 2026-11-20 (operator): before the turn closes, an INDEPENDENT verifier
        # reads the agent's own FINAL message against the request and its plan. If
        # it is incomplete, give the agent ONE more bounded round (`turn_verify`).
        # 2026-12-21 (autodebug 20261220-1405): no verifier bounce after a
        # BLOCKING stop — the turn closes with its stop reason instead.
        _tv_bounce = None
        if not _blocked_stop(_kg_stop_reason, sess=sess, goal_mode=goal_mode):
            _tv_bounce = _turn_verify_bounce(answer, _request_thread_text, sess,
                                             _turn_verify_used)
        if _tv_bounce:
            _turn_verify_used += 1
            msgs.append({"role": "assistant", "content": answer})
            _inject(_tv_bounce, "verifier")
            continue
        # steer-immediacy (9steer1): the keepgoing gates above already continue
        # on a steer in most paths, but a budget/blocked stop can still reach
        # this final close with a steer queued DURING the last generation.
        # Drain it here and take one more round -- never stream/close on the
        # pre-steer prose while a steer is stranded for a redelivered turn.
        if has_steer(sess["id"]) and not is_aborted(sess["id"]):
            msgs.append({"role": "assistant", "content": answer})
            _drain_inbound(sess, msgs, _inject, on_event)
            continue
        for ch, t in collected:
            on_delta(ch, t)
        final_answer, think = answer, think
        break
    # 2026-12-06: initialised OUTSIDE the closing block: the honest stop below reads
    # it even when the block never ran (a normal prose answer).
    _mid_work = False
    _last_work_tool = ""
    if (not final_answer and not _hitl and not is_aborted(sess["id"])
            and not (goal_mode and _kg_stop_reason)
            # 2026-12-21 (autodebug 20261220-1405): the forced close is the
            # verifier's second relaunch door (its verdict re-arms work
            # rounds below) — after a BLOCKING stop the turn closes with
            # the gate's own error, exactly like a user abort does.
            # 2026-12-27 (operator: "interrupting abruptly is now the
            # standard"): the door stays shut ONLY for the lifecycle
            # blockers. A `no_progress` / stale stop opens it (`closure=
            # True`): the model gets ONE closing round to report, or to run
            # the action it was about to — the verifier is held off for
            # such a stop below (`_verifier_ok`), so nothing is relaunched.
            and not _blocked_stop(_kg_stop_reason, closure=True)):
        # JAG-78b: the loop ran out of tool steps without a prose answer — force
        # one, but BUFFER it. Streaming it live leaked raw tool-call JSON into
        # the user's chat bubble when the model kept acting instead of answering
        # (the JSON guard below only protected the PERSISTED text, not the stream).
        # JAG-84: a forced "final" that is only an ANNOUNCEMENT ("I'm proceeding with…") is
        # not an answer — retry (bounded) asking for the RESULT, not a promise.
        # d42c81791c83: this close happens OUTSIDE the loop (the model never produced a
        # valid action), so no gate above can reach it — and measured 2026-11-07 it
        # was the only close with no verify-class message at all. The verdict costs
        # ZERO extra rounds: `_inject` only appends to `msgs`, and the forced call
        # below sends both messages in the same request.
        if (_total_work_steps and not _request_verified
                and not is_aborted(sess["id"]) and _request_thread_text):
            _request_verified = True
            _inject(_forced_close_verify_text(_request_thread_text), "forced-close-verify")
        _inject(
            "Answer the user now in plain text. Do not emit JSON, and do NOT "
            "announce future work: report the RESULT you already have (what "
            "you did, what you found, what is still missing).", "final")
        # 2026-11-16: a turn that just failed with `empty_reply` gets ONE forced
        # answer, not three. The model already produced nothing four times; three
        # more "give me the RESULT" rounds only added rows to the chat (measured
        # session b7329cccf94c: three `final` injections after every failed turn).
        # 2026-12-27 (operator: "interrupting abruptly is now the standard"): a
        # `no_progress` stop earns the SAME one-round courtesy — the model gets a
        # single closing round to report (or to run the action it was about to),
        # never a three-round re-argue of a spin the fact-free cap just measured.
        _final_tries = 1 if _kg_stop_reason in ("empty_reply", "no_progress") else 3
        # 2026-12-05: the closing rounds no longer treat WORK as a failed answer. A
        # round that carries a VALID ACTION is executed below and handed back its
        # attempt (up to CHAT_CLOSE_ACTIONS times), so the harness stops a turn only
        # when the model has really stopped working — not while it is still fixing
        # the reported bug. Only a round with neither real prose nor an executable
        # action consumes one of the `_final_tries` attempts.
        _tries = _final_tries
        _steer_close_left = 3  # 9steer1: bounded drain-and-continue rounds
        _work_left = CHAT_CLOSE_ACTIONS
        # 2026-12-05: the forced close owes the SAME independent verdict as a
        # normal close. Measured live: the loop spent its tool budget, this path
        # asked for prose, the model answered "NON ANCORA DIMOSTRATO — manca la
        # parte decisiva", and the turn was still recorded `goal_reached`. The
        # verifier can grant work rounds OR make the stop honest (`incomplete`).
        try:
            from longrun.plan import turn_verify as _tv_cfg
            _tv_max = int(_tv_cfg.config().get("max_rounds") or 0)
        except Exception:  # noqa: BLE001 — the verifier is optional
            _tv_max = 0
        # 2026-12-12 (operator: "you got stuck in verification of end turn never
        # stopping it"): a COMPLETED, independently verified goal must not re-arm
        # this verifier. `goal_mode` is False once a goal completes, so the old gate
        # turned the verifier ON exactly for the goal it had just closed — 24 rounds
        # of judge calls (7.09M tokens measured) re-opening finished work.
        # 2026-12-27 verifier held OFF for no_progress; narrowed 2026-12-29
        # (operator): with OPEN steps the verdict MUST run — `_blocked_stop`
        # above returns False only then, so a spun turn with open todos is
        # judged (bounded by _tv_max below, recorded incomplete when spent)
        # instead of closing silently, while a no_progress stop with nothing
        # open still skips the verifier and cannot re-arm the measured spin.
        _verifier_ok = bool(_total_work_steps and not autonomous and not plan_only
                            and not goal_mode and _request_thread_text
                            and not _blocked_stop(_kg_stop_reason, sess=sess,
                                                  goal_mode=goal_mode)
                            and not _goal_already_closed(sess))
        # 2026-12-07 (session `Git_merger`): the verifier's CONTINUE re-arm is
        # one-shot, so a model that keeps WORKING on the fix it was told is still
        # incomplete runs out of closing rounds and the turn is cut mid-work —
        # "⏸ Stopped while still working … Ask me to continue" for work the harness
        # knows is unfinished. While the verifier's last verdict says INCOMPLETE and
        # the model is still working, each spent work allowance is re-armed, bounded
        # by CHAT_MIDWORK_REARMS (0 = the old cut).
        _midwork_left = CHAT_MIDWORK_REARMS
        while _tries > 0:
            _tries -= 1
            forced = []

            def _cap_final(ch, t, _c=forced):
                if ch == "think":
                    on_delta("think", t)
                else:
                    _c.append((ch, t))

            _t_model = time.time()
            _phase(on_event, sess["id"], "model", model=model)
            _requested_model = model
            try:
                final_answer, think, model = _server().stream_with_fallback(
                    msgs, model, "chat", _cap_final, usage=chat_usage,
                    timeout=_model_call_timeout(), cancel=_abort_now,
                    on_failover=_on_failover,
                    explicit=(_intended_model is not None and model == _intended_model))
                _note_fallback(_requested_model, model)
            except Exception as _e:  # noqa: BLE001 — record the attempt, then surface it
                _record_usage(latency_ms=int((time.time() - _t_model) * 1000),
                              status="failed",
                              error="%s: %s" % (type(_e).__name__, str(_e)[:160]))
                # 2026-12-08: same blind spot as the main call — keep the exception.
                try:
                    from longrun.core import diagnostics as _diag
                    _diag.record_failure(_e, sess.get("id"), where="chat.model.close",
                                         run=getattr(trace, "id", None))
                except Exception:  # noqa: BLE001 — a record must never mask the failure
                    pass
                # J16.1 (B): the closing round's model call failed too — close with
                # the PRECISE control cause instead of raising out of the turn.
                try:
                    from longrun.core import diagnostics as _diag_c
                    _c_issue = _diag_c.classify_model_error(
                        _e, getattr(_e, "failed_model", None) or model, sess.get("id"))
                except Exception:  # noqa: BLE001
                    _c_issue = {"code": "provider.request_failed",
                                "message": _exc_text(_e, 200)}
                _kg_stop_reason = "model_error"
                publish("model.error", session=sess["id"],
                        model=getattr(_e, "failed_model", None) or model,
                        requested_model=model,
                        code=str(_c_issue.get("code") or "provider.request_failed"),
                        error=_exc_text(_c_issue.get("message") or _e),
                        disposition="closing", attempt=0, of=0,
                        stage="chat.close", retry=False)
                final_answer = (
                    "The model call failed while closing the turn (%s): %s. Nothing "
                    "was lost — the session is resumable."
                    % (str(_c_issue.get("code") or "provider.request_failed"),
                       _exc_text(_c_issue.get("message") or _e)))
                break
            finally:
                _phase(on_event, sess["id"], "idle")
            _record_usage(latency_ms=int((time.time() - _t_model) * 1000))
            # 2026-12-03 (session 5033e643711a, "Master"): the loop can end while the
            # model still OWES a mandatory action — here `evolve.commit` — and this
            # forced "answer in prose, do NOT emit JSON" round then DROPPED it: the call
            # was rejected three times as "an announcement/JSON", the commit never ran,
            # and the turn closed on a false "Done." (the operator: "where is the commit?
            # where is the restart?"). A VALID tool call in the closing rounds is NOT a
            # stray announcement — run it and let the model report the RESULT next round,
            # so the turn can never end with a still-owed, executable action on the table.
            _closing = extract_action(final_answer) if final_answer else None
            _closing_tc = (_chat_tool_call(_closing, api_v02)
                           if (tool_ctx and _closing) else None)
            # JAG-183 (2026-12-19): the closing round must NOT re-run the
            # verbatim call the main loop just REFUSED as a repeated failure.
            # A stuck model that kept re-issuing a FAILED call is broken out of
            # the main loop by `blocked_repeat`; `final_answer` then still holds
            # its last JSON call, and this closing path executed it a SECOND
            # time (measured: 3 `adb ... input tap` blocks in the loop, then one
            # more real exit-1 run here — the anti-loop guard bypassed, execs=2).
            # Drop it so the round asks for prose instead; every OTHER closing
            # call (a still-owed real action) still runs unchanged.
            if _closing_tc and _kg.tool_hash(*_closing_tc) == _last_failed_hash:
                _closing_tc = None
            if _closing_tc and _kg.tool_hash(*_closing_tc) in _broken:
                _closing_tc = None
            if _closing_tc and _is_mint_tool(_closing_tc[0], _repeat_mint):
                _ct_mh = _kg.tool_hash(*_closing_tc)
                if _ct_mh in _mint_seen or _ct_mh in _mint_failed:
                    _closing_tc = None
            # 2026-12-26 (operator order, third recurrence): the closing
            # path must honour the SUCCESSFUL-repeat refusal too. It runs
            # a still-owed action — but a verbatim call the main loop has
            # already answered from cache/receipt this turn (its identical
            # observation repeated to the guard's own entry threshold) is
            # not owed: it already ran, and re-executing it here bypassed
            # the guard entirely (measured: a scripted identical `shell`
            # call blocked in the loop was re-executed 6 more times by the
            # closing rounds, under the raw uncanonicalised name). Drop it
            # and ask for prose, exactly like the failed twin above.
            if _closing_tc:
                _ct_h = _kg.tool_hash(*_closing_tc)
                _ct_cap = (1 if _closing_tc[0] in _repeat_receipt
                           else _repeat_success_cap)
                if _same_obs_n.get(_ct_h, 0) >= _ct_cap:
                    _closing_tc = None
                elif (_closing_tc[0] == "fs.read"
                      and isinstance(_closing_tc[1], dict)
                      and _closing_tc[1].get("path")):
                    # The per-path twin: a varying-window re-read chain is
                    # counted per PATH (`_read_norm_n` / `_read_overlap_n`),
                    # never in `_same_obs_n` — the closing path must
                    # honour that refusal too, or it re-reads the file the
                    # guard just answered from cache.
                    _ct_rp = _norm_path_key(_closing_tc[1].get("path"), sess)
                    if (_read_norm_n.get(_ct_rp, 0) >= _repeat_success_cap
                            or _read_overlap_n.get(_ct_rp, 0)
                            >= _repeat_success_cap):
                        _closing_tc = None
            if _closing_tc:
                _ct_raw, _ct_args = _closing_tc
                _ct = _card_tool_name(_ct_raw, _ct_args)
                try:  # 2026-12-14: narration must never kill the close
                    _ct_say = _reply_prose_before_call(_visible_reply(final_answer))
                except Exception:  # noqa: BLE001
                    _ct_say = ""
                _ct_ev = on_event("tool.call", session=sess["id"], tool=_ct,
                                  args=_card_args(_ct_raw, _ct_args), inline=True,
                                  say=(_ct_say or None))
                try:
                    _ct_res = api_v02.gated_call(
                        _ct_raw, _ct_args, run_id=sess["id"],
                        timeout=CHAT_APPROVAL_WAIT,
                        workspace=chat_workspace(sess),
                        obs_max=CHAT_OBS_FULL, hist=msgs,
                        trace=_effect_trace(sess), announce=False)
                except Exception as _ce:  # noqa: BLE001 — a tool failure must not kill the close
                    _ct_res = {"status": "error", "error": str(_ce)}
                _ct_sub = _ct_res.get("result") or {}
                _ct_obs = (_ct_res.get("observation") or _ct_res.get("error")
                           or _ct_res.get("status") or "")
                _ct_gobs, _ct_gerr = _gate_observation(_ct_raw, _ct_res)
                if _ct_gobs:
                    _ct_obs = _ct_gobs
                _ct_ok = (_ct_res.get("status") == "executed"
                          and _ct_sub.get("ok") is not False
                          and _ct_sub.get("exit_code") in (None, 0))
                if _ct_ok:
                    _note_chat_mutation(sess, _ct_raw, _ct_args, state=_deliv_state)
                    _note_chat_verification(_ct_raw, _ct_args, sess, _deliv_state)
                on_event("tool.result", session=sess["id"], tool=_ct, ok=_ct_ok,
                         args=_ct_args, output=str(_ct_obs),
                         exit_code=_ct_sub.get("exit_code"),
                         backend=_ct_sub.get("backend") or "harness",
                         data=_ct_sub.get("data"),
                         caused_by=(_ct_ev or {}).get("id"),
                         summary=("error" if not _ct_ok else ""), inline=True)
                try:
                    persist_tool_card(sess, _ct, _ct_ok, args=_ct_args,
                                      result=(_ct_sub.get("stdout") or str(_ct_obs)),
                                      error=(_ct_sub.get("stderr")
                                             or _ct_sub.get("error") or _ct_gerr or ""),
                                      exit_code=_ct_sub.get("exit_code"),
                                      backend=_ct_sub.get("backend") or "harness",
                                      node=_cur_node(), after=_after(),
                                      data=_ct_sub.get("data"),
                                      say=(_ct_say or None))
                except Exception:  # noqa: BLE001 — the card is best-effort
                    pass
                _mid_work = True
                _last_work_tool = _ct
                msgs.append({"role": "assistant", "content": final_answer or ""})
                _inject(
                    "Observation for tool %s:\n%s\n\nNow report the RESULT in plain "
                    "prose — what you actually did, with that evidence."
                    % (_ct, str(_ct_obs)[:CHAT_OBS_FULL]), "observation")
                if _work_left > 0:
                    # the model is still WORKING, not stalling: this round did not
                    # consume an "answer now" attempt (see CHAT_CLOSE_ACTIONS).
                    _work_left -= 1
                    _tries += 1
                elif (_final_incomplete and _midwork_left > 0
                      and not is_aborted(sess["id"])):
                    # 2026-12-07 (session `Git_merger`): the verifier has already
                    # judged this turn INCOMPLETE and the model is STILL working on
                    # it — the closing allowance is spent, but dead-ending here
                    # leaves the operator a "⏸ Stopped while still working … Ask me
                    # to continue" for work the harness KNOWS is unfinished. Grant
                    # another work allowance instead, bounded by CHAT_MIDWORK_REARMS
                    # so a genuinely stuck model still stops.
                    _midwork_left -= 1
                    _work_left = CHAT_CLOSE_ACTIONS
                    _tries += 1
                    _inject(_turn_verify_text((_final_incomplete or {}).get("missing")),
                            "verifier")
                final_answer = None
                continue
            if ((final_answer or "").strip() and not looks_like_json_action(final_answer)
                    and not _looks_like_promise(final_answer)):
                _mid_work = False
                _vv = None
                if (_verifier_ok and _turn_verify_used < _tv_max
                        and not is_aborted(sess["id"])):
                    _vv = _turn_verify_verdict(final_answer, _request_thread_text, sess)
                if _vv is not None and not _vv.get("ok"):
                    # The turn is NOT done, whatever the plan says. Grant a real
                    # work round (bounded by `turn_verify.max_rounds`) instead of
                    # shipping the incomplete answer; if the next reply is still
                    # judged incomplete once the budget is spent, the stop below
                    # is recorded as `incomplete`, never `goal_reached`.
                    _turn_verify_used += 1
                    _final_incomplete = _vv
                    # 2026-12-06: the verifier just said the work is NOT done, so
                    # RE-ARM the closing work allowance. Measured session
                    # `architect`: the verifier bounced a prose answer, the model
                    # spent its last actions on the fix, and the turn was cut in
                    # the middle of it — the pool had been spent BEFORE the bounce.
                    _work_left = max(_work_left, CHAT_CLOSE_ACTIONS)
                    msgs.append({"role": "assistant", "content": final_answer})
                    _inject(_turn_verify_text(_vv.get("missing")), "verifier")
                    final_answer = None
                    work_steps = 0
                    _tries += 1
                    continue
                if _vv is not None and _vv.get("ok"):
                    _final_incomplete = None
                # steer-immediacy (9steer1): a steer arriving during THIS
                # closing call is drained before the closing call's answer
                # ships; bounded so a steer storm cannot hold the turn open.
                if (_steer_close_left > 0 and has_steer(sess["id"])
                        and not is_aborted(sess["id"])):
                    _steer_close_left -= 1
                    msgs.append({"role": "assistant", "content": final_answer})
                    _drain_inbound(sess, msgs, _inject, on_event)
                    final_answer = None
                    _tries += 1
                    continue
                for ch, t in forced:  # only a REAL reply reaches the user live
                    on_delta(ch, t)
                break
            msgs.append({"role": "assistant", "content": final_answer or ""})
            _mid_work = False
            if (_final_incomplete and _midwork_left > 0
                    and not is_aborted(sess["id"])):
                # 2026-12-13 (operator, live session `architect`: *"the chat
                # stops with a thought after the response and does not continue
                # … even if the verifier said it had to continue"*): the closing
                # round ended on an ANNOUNCEMENT of the next action while the
                # independent verifier had ALREADY judged the turn INCOMPLETE.
                # The generic "give me the RESULT" nudge asks for a result the
                # model cannot have (the verifier says the work is still
                # missing), so the model can only re-announce, `_tries` runs out
                # and the turn dies mid-intent — measured: 75 rounds / 63 steps /
                # 5.33M tokens closed as `incomplete` on "Prima verifico se ho un
                # verbo che legge il DOM" (the reasoning even said "Let me go").
                # An announcement to finish work the verifier still owes IS the
                # model "still working": grant a real WORK round — the SAME
                # bounded re-arm the executed-call path below/above uses — and
                # ask for the TOOL CALL, not for prose.
                _midwork_left -= 1
                _work_left = CHAT_CLOSE_ACTIONS
                _mid_work = True
                _tries += 1
                _inject(_turn_verify_text((_final_incomplete or {}).get("missing")),
                        "verifier")
            else:
                _inject(
                    "That was still an announcement/JSON, not a result. Give the "
                    "final RESULT in plain prose now.", "final")
        else:
            # last resort: stream whatever prose we have (never leak JSON)
            if final_answer and not looks_like_json_action(final_answer):
                for ch, t in forced:
                    on_delta(ch, t)
    # 2026-12-05: the stop is HONEST. When the independent verifier judged the
    # final message incomplete (and the work rounds are spent), the turn did not
    # reach its goal: `goal_reached` here would be the harness agreeing with an
    # answer that itself says the work is missing.
    if _final_incomplete and not is_aborted(sess["id"]) and not goal_mode:
        _kg_stop_reason = "incomplete"
    elif _mid_work and not is_aborted(sess["id"]) and not goal_mode and not _kg_stop_reason:
        # The closing rounds ended right after an EXECUTED action: the turn was
        # still working. That is a budget stop, never `goal_reached`.
        _kg_stop_reason = "budget"
    answer = final_answer or answer
    if trace:
        # B-6: `ctx_stats["memories"]` carries the injected memory BODIES (used by
        # the end-of-turn usage check). They are already in the prompt, so copying
        # them into every run's spans JSON would be a second copy in the runs DB.
        _span_ctx = ({k: v for k, v in ctx_stats.items() if k != "memories"}
                     if ctx_stats else None)
        trace.span("llm.chat", model=model, context=_span_ctx)
        trace.llm_call(msgs, answer + think)
    # JAG-449: HARDEN "never end on open todos". The keepgoing stop block used to
    # raise the human gate here; EV-39 moved the card to the `human.ask` tool, so
    # what remains is the HONEST STATUS of the turn: an explicit `/goal` that did
    # not reach evidence-backed completion says so, and a stop with open steps is
    # published as `plan.stopped` (the operator sees the list; no card is opened
    # on the agent's behalf). Explicit user goals have a human present even though
    # their model turn is autonomous.
    _goal_incomplete = False
    # 2026-11-15: the turn's stop reason is part of the persisted summary now, so the
    # "✓ work complete / ⏸ stopped with open steps" line no longer has to be a
    # transient `plan.stopped` bubble that vanished on reload.
    _turn_stop = _kg_stop_reason or ""
    if (not _hitl and not _user_pivot and (not autonomous or goal_mode) and not plan_only
            and not is_aborted(sess["id"])):
        try:
            _g2 = taskgraph.load(sess["id"]) or {}
            _all2 = taskgraph.plan_nodes(_g2)
            _open2 = [n for n in _all2 if n.get("status") in taskgraph.OPEN_STATUSES]
            _goal_incomplete = goal_mode and not taskgraph.goal_complete(_g2)
        except Exception:  # noqa: BLE001 — the gate must never break a turn
            _all2, _open2, _goal_incomplete = [], [], goal_mode
        _reason2 = _kg_stop_reason or "open_todos"
        _turn_stop = _kg_stop_reason or ("open_todos" if _open2 else "")
        if _open2 and not _kg_stop_reason:
            # JAG-501: report the REAL cause. `_kg_stop_reason` is set by every
            # typed stop; when the loop ended without one, the honest cause is
            # "open_todos". Guarded so one stop is not published twice.
            on_event("plan.stopped", session=sess["id"], reason=_reason2,
                     open=len(_open2), total=len(_all2), rounds=_kg_rounds,
                     duration_s=round(time.time() - _kg_started, 1),
                     difficulty=_diff_level)
        elif _kg_stop_reason == "incomplete":
            # The verifier already published the loop's stop as `goal_reached`;
            # the LAST event of the turn must carry the honest reason, which the
            # run ledger and the operator's turn footer read.
            on_event("plan.stopped", session=sess["id"], reason="incomplete",
                     open=len(_open2), total=len(_all2), rounds=_kg_rounds,
                     duration_s=round(time.time() - _kg_started, 1),
                     difficulty=_diff_level)
    # 2026-11-15: the turn's own summary, persisted ON the answer (never a transient
    # event the chat loses on reload): duration + rounds + steps + tokens, exactly
    # the numbers the run ledger reports.
    _turn_stats = {"duration_s": round(time.time() - _turn_t0, 1),
                   "iterations": int(iters),
                   "steps": int(_total_work_steps),
                   "tokens": int(_total_prompt + _total_completion),
                   "stop_reason": _turn_stop or None,
                   "goal_turn": bool(goal_mode)}
    meta = {"model": model, "node": _cur_node()}
    # The reply to persist: the model's prose when the last message was prose with its
    # call appended (the call already ran), else the synthetic "still an action" note.
    # See `_answer_from_reply` — the decision is a pure function so it is pinned by test.
    content = _answer_from_reply(answer)
    if _mid_work and not _hitl and not is_aborted(sess["id"]):
        # The closing rounds ended right after an executed action: the model was
        # mid-work, not out of answers. Say what ran and how to resume.
        try:
            _g_open = taskgraph.load(sess["id"]) or {}
            _n_open = len([n for n in taskgraph.plan_nodes(_g_open)
                           if n.get("status") in taskgraph.OPEN_STATUSES])
        except Exception:  # noqa: BLE001 — the count must never break a close
            _n_open = 0
        content = _mid_work_close_text(_last_work_tool, _n_open)
    if _hitl:
        # EV-39: the turn asked the operator (human.ask). The visible reply is the
        # QUESTION — the model's own prose was written before the human answered,
        # so showing it would read as a conclusion nobody agreed to.
        _hitl_count = _hitl.get("open_total") or len(_hitl["open"])
        content = ("⏸ Your decision is needed: %s" % _hitl["question"]
                   if _hitl.get("question") else
                   "⏸ Paused: %d open step(s) await your decision "
                   "(see the HUMAN IN THE LOOP card)." % _hitl_count)
        meta = {"model": model, "hitl": True, "node": _cur_node(),
                "open": len(_hitl["open"]), "reason": _hitl["reason"],
                "question": _hitl.get("question") or "",
                "options": _hitl.get("options") or [],
                "hitl_open": _hitl["open"]}   # JAG-295: replayable card payload
    elif _goal_incomplete:
        _reason = _kg_stop_reason or "goal_incomplete"
        # The reason CODE alone reads like a policy decision ("the harness decided to
        # stop"), so the operator could not tell WHY a goal stopped. Name the cause and
        # quote the reply the model kept failing to make executable.
        if _reason == "no_valid_action":
            content = ("⏸ Goal incomplete: the model sent %d replies in a row that were "
                       "not an executable action (reason 'no_valid_action'), so the turn "
                       "stopped before the plan had evidence-backed completion."
                       % _invalid_cap)
        else:
            content = ("⏸ Goal incomplete: stopped with reason '%s' before the current "
                       "plan had evidence-backed completion." % _reason)
        if _last_rejected:
            content += ("\nLast rejected reply: " + _last_rejected.replace("\n", " "))
        meta = {"model": model, "goal_incomplete": True, "reason": _reason,
                "node": _cur_node(), "last_rejected": _last_rejected}
    if (looks_like_json_action(content) and not _final_is_artifact) or not content:
        # JAG-64/78b: last-resort guard — never show/persist raw tool-call JSON
        # (or an empty turn). Summarise the plan state instead of leaking JSON.
        # JAG-304: a confirmed JSON artifact (checked via _looks_like_action_dict)
        # is the model's ANSWER and must pass this guard untouched.
        try:
            _g = taskgraph.load(sess["id"])
            _nodes = taskgraph.plan_nodes(_g)
            _done = sum(1 for x in _nodes if x.get("status") == "done")
        except Exception:  # noqa: BLE001
            _nodes, _done = [], 0
        content = (("Plan updated: %d/%d steps completed. Tell me how to proceed "
                    "or let me continue." % (_done, len(_nodes))) if _nodes else
                    "⚠ Empty reply from the model — no answer was produced, so this turn is not complete.")
        if not _nodes and not _kg_stop_reason:
            _kg_stop_reason = "empty_reply"
            _turn_stop = "empty_reply"
            try:
                _turn_stats["stop_reason"] = "empty_reply"
            except Exception:  # noqa: BLE001 — a stats stamp must never break the close
                pass
        meta = {"model": model, "synthesised": True,
                "reason": "model emitted JSON instead of a prose reply"}
    # Round 102 (A54 r101 item 5): a reply the transport CUT as a repetition loop was
    # persisted verbatim, and `stores.turn_reply` returns exactly these messages — so
    # the operator read a truncated paragraph as a finished answer. The text stays
    # (it is real work) but every message whose text was cut now SAYS it is
    # incomplete, in place, so both `turn_reply` modes and a reload agree. Matching is
    # by EQUALITY against this turn's cut texts (round 102b, A54 r102 item 2): an
    # echo of the same text and an EARLIER cut are covered; a reply that merely
    # continues the cut's opening is a different answer and is left alone.
    if _cut_texts:
        content = _cut_mark(content, _cut_texts)
        for _m in msgs[_turn_base:]:
            if isinstance(_m, dict) and _m.get("role") == "assistant":
                _m["content"] = _cut_mark(_m.get("content"), _cut_texts)
    # After-stage governance (output guardrail): the turn's FINAL content is
    # judged claim-by-claim against the hits this turn retrieved
    # (ctx_stats["memories"]) and the verdict is recorded through
    # governance.decide(stage="after") on the governance.after event — the
    # same record shape as a before_tool decision. Enforcement is the
    # config-driven harness.after_stage mode (default log-only: the answer
    # below is delivered byte-identical; only block mode, explicitly
    # configured, may replace it). No hits = a recorded skip; any guardrail
    # error fails open inside evaluate() and is only recorded here.
    try:
        from longrun.harness import after_stage as _after_stage
        _as_hits = [{"id": _h.get("mid"), "content": _h.get("content")}
                    for _h in ((ctx_stats or {}).get("memories") or [])
                    if isinstance(_h, dict) and _h.get("content")]
        _as_mode = _after_stage.resolve_mode()
        if _as_mode != "off":
            def _as_record(_rec, _mode=_as_mode):
                publish("governance.after", session=sess["id"], **_rec)
            content, _as_rec = _after_stage.evaluate(
                content, _as_hits, mode=_as_mode, record=_as_record)
            if _as_rec is not None and _as_rec.get("decision") == "forbidden" \
                    and _as_mode == "block":
                meta = dict(meta or {}, after_stage=_as_rec)
    except Exception:  # noqa: BLE001 — the guardrail must never break a turn
        pass
    # JAG-172: PERSIST the agentic history of this turn (tool calls, observations,
    # nudges) into the transcript. Before, only the final assistant reply was
    # stored, so every tool observation was discarded at the turn boundary: the
    # model lost its own work between turns and the ctx meter measured a prompt
    # that never grew (session test: 15 msgs / 5 KB vs 161 tool cards → a
    # genuinely full context read as 2%). Marked `internal` so the UI keeps
    # rendering these from tool_cards/injects (no duplicate bubbles) while
    # `context_engine` still counts them.
    #
    # 2026-11-29: `internal` HIDES these from the UI, NOT from the model. The model
    # DOES read them back: `assemble_turn` feeds every `sess["messages"]` entry
    # (internal included) through `context_engine.build`, and `completion_body`
    # copies `{role, content}` verbatim (rllm.py:1061 — no `internal` filter, no
    # marker scrub; the previous claim here was wrong). So a rejected native-markup
    # reply stored RAW re-primes the model every turn: measured on session `telegram`,
    # 135/253 model-facing messages carried the marker, `compact` dropped 0, and the
    # retry storm never converged. Redact the marker on the way in.
    try:
        # JAG-796: the MODEL-facing steer copy carries the "[user steering — …]"
        # prefix and must NOT be persisted here: the operator's real message was
        # already written (and is rendered) by `stores.adopt_live_steers`, so
        # folding this copy too showed the same steer twice.
        _extra = []
        for _m in msgs[_turn_base:]:
            if (isinstance(_m, dict) and _m.get("role") in ("user", "assistant")
                    and not _m.get("_steer_ctx") and not _m.get("_durable")):
                _c = _m.get("content")
                # 2026-11-29: redact ONLY the model's own turns. A native-markup
                # assistant turn is machine text the model must not read back; but a
                # `user` message can be a TOOL OBSERVATION — a file dump that
                # legitimately CONTAINS markup (e.g. reading `textkit.py`, whose
                # docstrings document the marker). Redacting that would silently
                # corrupt the agent's view of its own source, so user content is
                # stored verbatim.
                if _m.get("role") == "assistant" and isinstance(_c, str):
                    _c = redact_dsml(_c)
                _extra.append(dict(_m, content=_c, internal=True))
        if _extra:
            sess.setdefault("messages", []).extend(_extra)
            save_session(sess)
    except Exception as _exc:  # noqa: BLE001 — persistence must never break a turn
        # IR-3 (1e9a932cbfec): `kind` is `publish`'s OWN positional arg — passing it here
        # raised `TypeError: publish() got multiple values for argument 'kind'`,
        # so this documented emit never produced an event. The marker is `what`.
        publish("graph.error", what="transcript.persist", error=str(_exc))
    # 2026-11-16 (operator): "each chat context status shall be visible in the sessions
    # webui even if not the active one". The router's real prompt_tokens of the LAST
    # request IS what this turn carried; the budget belongs to the model that served it.
    # Recorded on the session the reply is about to save, so `list_sessions` reads ONE
    # number — no second estimator, no per-row prompt build.
    try:
        _ctx_used = int(real_prompt_tokens(sess["id"]) or 0)
        _ctx_budget = int(context_budget(model) or 0)
        if _ctx_used and _ctx_budget:
            sess["ctx"] = {"tokens_used": _ctx_used, "budget_tokens": _ctx_budget,
                           "pct": round(_ctx_used / _ctx_budget * 100, 1),
                           "model": model, "at": round(time.time(), 3)}
    except Exception:  # noqa: BLE001 — a meter must never break a turn
        pass
    meta.update(_turn_stats)   # survive every earlier `meta = {...}` branch
    # Output filter (diagram "Safety Controls › Output filter"): the model's own
    # answer is the LAST model-bound surface and until now nothing scrubbed it —
    # `_scrub_result_secrets` covered tool observations only, so a secret VALUE or
    # a credential URL echoed into the reply reached the chat AND the stored
    # transcript, contradicting the operator rule "secrets ... never in logs or
    # chat". `scrub_text` is the SAME one home as the tool-result scrubber. Runs
    # BEFORE both writes below: `append_message` persists `content` and
    # `_emit_final_reply` echoes the SAME `content` live. `think` stays raw so the
    # `think_chars` stat is unchanged; only its PERSISTED copy is scrubbed.
    # Fail-open: a scrub must never end a turn.
    _reasoning = think.strip() or None
    try:
        from longrun.tools import tools as _tsec
        content = _tsec.scrub_text(content)
        _reasoning = _tsec.scrub_text(think).strip() or None
    except Exception:  # noqa: BLE001 — a scrub must never end a turn
        pass
    reply = append_message(sess, "assistant", content, reasoning=_reasoning,
                           meta=meta)
    # 2026-11-11 (operator: "in sessione devo vedere tutto quello che succede"): the
    # deltas carry the MODEL's words; this event carries the reply that was STORED,
    # which differs whenever the harness synthesised the ending (a HITL stop, a goal
    # that stopped, a JSON action replaced by a summary, an empty turn). Without it
    # the live chat showed one text and the session another until a reload.
    _emit_final_reply(on_event, sess, content, _hitl, node=_cur_node(),
                      ts=(reply or {}).get("ts") if isinstance(reply, dict) else None,
                      **_turn_stats)
    # Round 164 (arXiv:2611.25760): the report becomes the record a later agent
    # resumes from, so its checkable claims are judged against this turn's calls
    # (and the session's own card history, so earlier work stays supported). The
    # answer is NEVER edited; a finding becomes one harness note beside it and one
    # append-only ledger row. Fail-open: an audit must never end a turn.
    try:
        from longrun.harness import work_report as _wr
        _past = []
        for _card in (sess.get("tool_cards") or [])[-200:]:
            if isinstance(_card, dict):
                _past.append({"tool": _card.get("tool"), "args": _card.get("args"),
                              "ok": _card.get("ok"),
                              "output": _card.get("result"),
                              "error": _card.get("error"),
                              "exit_code": _card.get("exit_code")})
        _audit = _wr.audit(content, _turn_trace + _past)
        if _audit.get("claims"):
            append_report_audit(sess["id"], _audit)
            publish("report.audit", session=sess["id"], verdict=_audit["verdict"],
                    claims=_audit["claims"], unsupported=_audit["unsupported"])
            _note = _wr.message(_audit)
            if _note:
                persist_inject(sess, "report.audit", _note,
                               after=len(sess.get("messages", [])))
    except Exception:  # noqa: BLE001 — the audit must never break a turn
        pass
    # Monitoring Layer (diagram: whole-conversation health): judge THIS turn's
    # tool/approval outcomes for a loop or friction and, when the observer is on,
    # record one `conversation.health` event. It never edits the answer, never
    # stops the turn and never blocks — the mode (config/tools.yaml
    # `conversation_health_mode`, default log-only) only decides whether the
    # verdict is published. Fail-open: an observer must never break a turn.
    try:
        _ch_verdict = conversation_health_report(_turn_health_events)
        if _ch_verdict:
            publish("conversation.health", session=sess["id"],
                    loop=_ch_verdict.get("loop"),
                    frustration=_ch_verdict.get("frustration"),
                    abort_rate=_ch_verdict.get("abort_rate"),
                    worst_run=_ch_verdict.get("worst_run"),
                    n=_ch_verdict.get("n"))
    except Exception:  # noqa: BLE001 — a health observer must never break a turn
        pass
    # B-6 (8aa7b92ea3b5): did the answer USE the memories the context engine injected?
    # Observability only — it never changes what was injected, and it is the only
    # signal that can tune the memory ranking by evidence instead of guesswork.
    try:
        from longrun.model import context_engine as _ce
        _muse = _ce.usage_signal(content, (ctx_stats or {}).get("memories") or [])
        if _muse.get("injected"):
            publish("memory.use", session=sess["id"], **_muse)
            # MEMOIR-lite (2d4722004007): that signal stops being observability-only. The
            # memories involved get their retrieval weight revised (bounded, no
            # model call), so a memory that keeps helping outranks one that only
            # shares words — and one that is retrieved but never used decays.
            try:
                from longrun.memory import attribution as _attrb
                _attrb.note((ctx_stats or {}).get("memory_ids") or [],
                            _muse.get("used_ids") or [])
            except Exception:  # noqa: BLE001 — attribution must never break a turn
                pass
    except Exception:  # noqa: BLE001 — a measurement must never break a turn
        pass
    try:
        # R6: the priced half of this turn comes from the same cost ledger the
        # Cost panel reads; a turn with no priced call leaves `usd` absent.
        _spent = {}
        try:
            from longrun.model import costs as _costs_mod
            _spent = _costs_mod.for_run(sess["id"], getattr(trace, "id", None)) or {}
        except Exception:  # noqa: BLE001 — pricing is optional
            _spent = {}
        runmetrics.finish(sess["id"], outcome=("user_abort" if is_aborted(sess["id"]) else ("error" if _kg_stop_reason in ("empty_reply", "model_error") or (meta or {}).get("error") else "done")),
                          # 2026-11-15: the LOOP iterations, not `_kg_rounds`. Every
                          # turn that finished inside its first tool budget reported
                          # `iterations: 0` (114 of 149 measured turns) because
                          # `_kg_rounds` only moves on a keepgoing continuation.
                          stop_reason=_kg_stop_reason, iterations=iters,
                          steps=_total_work_steps,
                          prompt_tokens=_total_prompt,
                          completion_tokens=_total_completion,
                          tokens=_total_prompt + _total_completion,
                          usd=_spent.get("usd") if _spent.get("calls") else None,
                          model=model, difficulty=_diff_level,
                          # the SAME clock the persisted summary prints
                          duration_s=_turn_stats.get("duration_s"),
                          goal_turn=bool(goal_mode))
        publish("run.metrics", session=sess["id"], metrics=runmetrics.get(sess["id"]))
    except Exception:  # noqa: BLE001 — metrics must never break a turn
        pass

    # S1 (2026-11-15): post-session local optimizer — reads traces and proposes
    # harness changes. Additive: failure here logs and continues, never breaks
    # the session. The optimizer writes proposals, not code changes.
    try:
        from longrun.evolve import optimizer as _opt
        if _opt.enabled():
            _opt.run(sess["id"])
    except Exception:  # noqa: BLE001 — optimizer must never break a session
        pass
    if _gate_fired:
        try:
            # 120fe6d79578: ONE event per turn with the gates that fired and whether real
            # work followed each. `GET /api/harness/cycle` aggregates it, so the
            # operator sees whether a gate earns its tokens instead of trusting it.
            on_event("harness.gates", session=sess["id"],
                     work_steps=_total_work_steps,
                     fired=[{"kind": g["kind"],
                             "work_after": _total_work_steps > g["work"]}
                            for g in _gate_fired])
        except Exception:  # noqa: BLE001 — a measurement must never break a turn
            pass
    publish("chat.done", session=sess["id"], message_id=len(sess["messages"]),
            model=model, think_chars=len(think), error=bool(meta.get("error")),
            duration_s=(_turn_stats or {}).get("duration_s"))
    try:  # JAG-133: records the turn's tool sequence for skill mining
        from longrun.util import skills_miner as _se
        if used_tools:
            # per-TURN key (not per-session): so mining sees sequences
            # repeated across different runs instead of always overwriting the same record.
            # OCM (2026-11-14): the row carries HOW the turn ended and WHAT it
            # asked for, so a mined candidate can be ranked and refused by
            # evidence instead of by frequency. Unknown (a row written before
            # this) is never read as a success.
            _se.record("%s#%.3f" % (sess["id"], time.time()), used_tools,
                       outcome=("error" if (meta or {}).get("error")
                                else ("corrected" if _is_correction(message) else "ok")),
                       purpose=message)
    except Exception:  # noqa: BLE001 — history must never break a turn
        pass
    # JAG-447: EFFECTIVE end-of-turn self-improvement (importance-gated reflection
    # + high-signal skill mining + audit ledger). Replaces the old decorative
    # JAG-128B nudge, which the model never saw and which offered the user nothing
    # to act on. Never blocking: any exception is swallowed inside the pass.
    _turn_cards = (sess.get("tool_cards") or [])[_cards_base:]
    _improvement_pass(sess, message, answer, used_tools, work_steps, model, meta,
                      evidence=_tool_evidence(_turn_cards), cards=_turn_cards)
    # JAG-129A: safety net — if the turn ends with open steps (e.g. after
    # an abort), it still publishes the end-of-turn metrics. `plan.incomplete`
    # coexists with `plan.stopped` emitted by the loop.
    try:
        _g = taskgraph.load(sess["id"])
        _nodes = taskgraph.plan_nodes(_g)
        # JAG-308: count only TRULY-open steps. `status not in ("done","cancelled")`
        # also counted `superseded` (a CLOSED state), so a session whose every step
        # was closed still reported "N open" and re-nagged on the next turn.
        _open = [n for n in _nodes if n.get("status") in taskgraph.OPEN_STATUSES]
        # 2026-11-15 (operator): "task shall not be abandoned (the plan can be
        # modified, superseded but not forgotten) — even if restart". The record
        # rides the GRAPH, so the next turn — or the first one after a restart —
        # states WHY these steps are still here instead of inheriting them
        # silently. Nothing is closed by this: it is bookkeeping, and it is
        # cleared by the first turn that closes every step.
        try:
            taskgraph.note_turn_end(
                _g, reason=(_kg_stop_reason
                            or ("finish" if _finished_cleanly else "turn-end")))
        except Exception:  # noqa: BLE001 — the record must never break a turn
            pass
        if _open:
            publish("plan.incomplete", session=sess["id"], open=len(_open),
                    total=len(_nodes),
                    items=[str(n.get("label", "")) for n in _open][:12])
    except Exception:  # noqa: BLE001
        pass
    # 2027-01-01 (operator mandate, Case 3 — "Architect ferma senza messaggio di
    # fine"): a session must never look "stopped like that" with no state. From the
    # operator's surface, a session WAITING for a live worker and a DEAD session were
    # indistinguishable. Every turn now closes with this DURABLE event carrying WHY,
    # the same reason the persisted turn summary records, so the UI (and a later
    # reader, after a reload) can always answer "did it finish, and if not, why".
    try:
        _end_reason = _turn_stop or ("final_message" if _finished_cleanly else "unknown")
        publish("turn.ended", session=sess["id"], reason=str(_end_reason),
                final=bool(_finished_cleanly), has_answer=bool((content or "").strip()),
                duration_s=(_turn_stats or {}).get("duration_s"))
    except Exception:  # noqa: BLE001 — an end marker must never break a turn
        pass
    try:  # JAG-69: deterministic Stop hooks at the end of the turn
        from longrun.tools import hooks
        hooks.run("Stop", run_id=sess["id"], observation=content)
    except Exception:  # noqa: BLE001 — a hook must never break a turn
        pass
    # JAG-93/JAG-447: post-turn reflection now lives inside `_improvement_pass`
    # (called above, importance-gated) so it is never run twice per turn.
    # 2026-12-13: a normally-ended turn leaves NO checkpoint — boot must not
    # resurrect it. (A parked turn returned early, so it never reaches here.)
    if _turnstate is not None:
        _turnstate.drop(sess["id"])
    return reply, model


def generate_plan(goal, model=None):
    sys = "\n\n".join(x for x in (system_prompt(), matrix_context(), PLANNER_PROMPT) if x)
    msgs = [{"role": "system", "content": sys}, {"role": "user", "content": goal}]
    # JAG-455: one model per turn — the legacy standalone planner uses the harness
    # default, never a separate `planner` role model (that was the LOCAL weights).
    model = routing.turn_model(None, model) or default_model()
    trace = RunTrace("plan", goal=goal, model=model)
    answer, think = router_stream(msgs, model, lambda ch, t: publish(
        "plan.think", channel=ch, text=t))
    trace.span("llm.plan", model=model)
    trace.llm_call(msgs, answer + think)
    data = extract_json(answer)
    steps = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("title"):
                steps.append({"id": uuid.uuid4().hex[:6], "title": str(item["title"])[:120],
                              "detail": str(item.get("detail", ""))[:300], "done": False})
    elif isinstance(data, dict) and data.get("title"):
        steps = [{"id": uuid.uuid4().hex[:6], "title": str(data["title"])[:120],
                  "detail": str(data.get("detail", ""))[:300], "done": False}]
    plan = {"goal": goal, "steps": steps, "updated": round(time.time(), 3)}
    write_json(store_path("plan.json"), plan)
    publish("plan.update", goal=goal, steps=steps, generated=True)
    trace.finish("done")
    return plan, answer, think, trace.id


# ---------------------------------------------------------------------------
# a81b48468504: `/plan` and `/spec` write a REVIEWED DOCUMENT. This is deliberately NOT
# `generate_plan()` above (that one writes data/plan.json steps, i.e. the todo
# side) and NOT the `plan_only` turn (the coordinator decomposition, which may not
# write files). These calls have no tools: they receive a bounded context block
# from `plan/docs.py` and return markdown only, so the document is written by the
# backend and the session gate is never bypassed.
# ---------------------------------------------------------------------------

PLAN_DOC_PROMPT = """You are the PLANNING phase of the Longrun harness. You have NO tools and you have NOT read the repository. Produce ONE markdown plan document that the operator will review and approve before any code is changed.

Return ONLY the markdown, no code fence around the whole document, no preamble. Use exactly these sections:

# Plan — <short title>
Status: proposed · Created: <YYYY-MM-DD>

## Request
<the operator's request, verbatim>

## Grounding
- Workspace: <from the supplied context>
- Facts: <what the supplied context actually says>
- Assumptions: <one bullet per assumption, each prefixed ASSUMPTION:>

## Approach
<the chosen route and why; the alternatives you rejected>

## Steps
1. <imperative step> — evidence of done: <command/file/check>
2. ...

## Verification
- <deterministic command or check>
- <live check / UI state>

## Risks & rollback
- <risk → mitigation / how to undo>

Rules: never invent a file path you were not given; when a path is unknown, name the area instead and mark it ASSUMPTION. Keep it under 1200 words. No implementation code longer than 15 lines."""

SPEC_DOC_PROMPT = """You are the SPECIFICATION phase of the Longrun harness. You have NO tools and you have NOT read the repository. Produce ONLY the markdown for `spec.md`, with this shape:

# <title> — Spec

## Why
## What Changes
## Impact
- Affected specs / code / stores / UI / config ...
## ADDED Requirements
### Requirement: <name>
The system SHALL ...
#### Scenario: <name>
- **WHEN** ...
- **THEN** ...
## REMOVED Requirements
## Open Questions

Rules: describe WHAT and WHY, behaviour-focused and testable (`WHEN`/`THEN`), and do not prescribe implementation unless an ambiguity would change the outcome. Never invent a file path you were not given; mark unknowns ASSUMPTION. No preamble, no code fence around the whole document."""

TASKS_DOC_PROMPT = """You are the TASK-BREAKDOWN phase of the Longrun harness. Given the spec below, produce ONLY the markdown for `tasks.md`:

# Tasks — <title>

<one sentence: the execution order and why>

1. <imperative step>
   - [ ] Subtask 1.1: <specific change>
   - [ ] Subtask 1.2: <test or verification>
2. <imperative step>
# Task Dependencies
- Task 2 depends on Task 1 (<one-line reason>)

Rules: one task per reviewable change, each with a test id placeholder (`<12hex>_<slug>`, minted by `python3 scripts/new_test.py "<goal>"`), no task that merely restates the spec, no implementation code. Mark unknowns ASSUMPTION. No preamble, no code fence around the whole document."""

CHECKLIST_DOC_PROMPT = """You are the ACCEPTANCE phase of the Longrun harness. Given the spec and tasks below, produce ONLY the markdown for `checklist.md`:

# Checklist — <title>

## <task or requirement group>
- [ ] <observable acceptance item>
- [ ] <the command/test that proves it>

## Final verification
- [ ] Deterministic gate: <command>
- [ ] Service restart + `ActiveEnterTimestamp` newer than the touched files
- [ ] One live check of the surface the operator touches
- [ ] No file outside the stated perimeter changed

Rules: every item is observable and testable, no restatement of the spec, no implementation detail. Mark unknowns ASSUMPTION. No preamble, no code fence around the whole document."""


def _doc_completion(system, user, model, kind, phase):
    """One markdown-only planner call; raises when no model or an empty answer."""
    model = routing.turn_model(None, model) or default_model()
    if not model:
        raise RuntimeError("no model available for document generation")
    try:
        # `publish(kind, **data)` owns `kind`: the payload calls it `doc_kind`
        # (same trap that killed the create route, live 2026-11-16).
        publish("docs.thinking", doc_kind=kind, phase=phase, model=model)
    except Exception:  # noqa: BLE001 — progress must not break the call
        pass
    msgs = [{"role": "system", "content": system},
            {"role": "user", "content": user}]
    answer, _think = router_stream(msgs, model, lambda ch, t: None)
    text = (answer or "").strip()
    if text.startswith("```") and text.rstrip().endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3:
            text = "\n".join(lines[1:-1]).strip()
    if not text:
        raise RuntimeError("the planner returned an empty document")
    return text, model


def generate_plan_doc(goal, model=None, context=""):
    """`(markdown, model)` for `/plan`; one call, no tools, no task-graph write."""
    system = "\n\n".join(x for x in (system_prompt(), matrix_context(), PLAN_DOC_PROMPT) if x)
    user = "REQUEST:\n%s\n\n%s" % (str(goal or "").strip(), context or "")
    return _doc_completion(system, user, model, "plan", "plan")


def generate_spec_docs(goal, model=None, context=""):
    """`({'spec.md','tasks.md','checklist.md'}, model)` for `/spec`.

    Three sequential markdown-only calls: separate artifacts are more reliable
    than one JSON blob, and a failure on any phase leaves no folder behind
    (`plan/docs.py` writes into a temp directory and only renames on success).
    """
    base = "\n\n".join(x for x in (system_prompt(), matrix_context()) if x)
    ask = "REQUEST:\n%s\n\n%s" % (str(goal or "").strip(), context or "")
    spec, used = _doc_completion(base + "\n\n" + SPEC_DOC_PROMPT, ask,
                                 model, "spec", "spec")
    tasks, used = _doc_completion(
        base + "\n\n" + TASKS_DOC_PROMPT,
        "%s\n\nSPEC (the source of truth):\n%s" % (ask, spec[:12000]),
        model, "spec", "tasks")
    checklist, used = _doc_completion(
        base + "\n\n" + CHECKLIST_DOC_PROMPT,
        "%s\n\nSPEC:\n%s\n\nTASKS:\n%s" % (ask, spec[:12000], tasks[:12000]),
        model, "spec", "checklist")
    return {"spec.md": spec, "tasks.md": tasks, "checklist.md": checklist}, used


AGENT_ACTIONS = ("todo.write", "plan_step", "complete_plan_step", "add_task",
                 "complete_task", "subagent", "note", "finish")

AGENT_PROMPT = (
    "You are the agent loop of the Longrun harness. Given the goal and the "
    "current harness state, decide ONE next action. Respond with ONLY a JSON "
    'object: {"thought": "<brief reasoning>", "action": "todo.write|'
    'plan_step|complete_plan_step|add_task|complete_task|subagent|note|finish", '
    '"todos": [{"label": "...", "deps": [], "why": "<why this step is needed>"}] (for todo.write), '
    '"title": "<for plan_step/add_task>", "id": "<for '
    'complete_plan_step/complete_task>", "detail": "<optional>", '
    '"goal": "<the subtask>" (for subagent — delegate ONE '
    'self-contained subtask to a child run and get its summary back; its step '
    'budget comes from config, so omit `max_steps`), '
    '"summary": "<required for finish>"}.'
)


def apply_agent_action(act, run_id=None, session=None, on_event=None):
    """Apply a parsed agent action; returns observation text.

    v0.6: when a run_id is given, the action is mirrored onto the run's task
    graph (plan_step/complete_plan_step/add_task/complete_task → nodes).

    2026-12-13 (operator: a harness-launched subagent must paint mid-through,
    inputs before outputs, like a registry one): the `subagent` branch hands
    `spawn` the caller's emitter, so EVERY child frame carries the parent
    session and reaches the live transcript instead of dying on the bare
    publish path with no session (the WebUI drops sessionless frames).
    """
    action = _TODO_ACTION_ALIASES.get(act.get("action"), act.get("action"))
    plan, tasks = load_plan(), load_tasks()
    if action == "plan_step":
        if not plan.get("goal"):
            plan["goal"] = act.get("detail") or act.get("title") or "goal"
        step = {"id": uuid.uuid4().hex[:6], "title": str(act.get("title", "step"))[:120],
                "detail": str(act.get("detail", ""))[:300], "done": False}
        plan.setdefault("steps", []).append(step)
        save_plan(plan)
        return _mirror_graph(run_id, act, "plan step added: %s (%s)" % (step["title"], step["id"]),
                             session)
    if action == "complete_plan_step":
        for s in plan.get("steps", []):
            if s.get("id") == act.get("id") or s.get("title") == act.get("title"):
                s["done"] = True
                save_plan(plan)
                return _mirror_graph(run_id, act,
                                     "plan step completed: %s" % s["title"], session)
        return "plan step not found"
    if action == "add_task":
        t = {"id": uuid.uuid4().hex[:6], "title": str(act.get("title", "task"))[:120],
             "status": "todo", "created": round(time.time(), 3)}
        tasks.setdefault("tasks", []).append(t)
        save_tasks(tasks)
        return _mirror_graph(run_id, act, "task added: %s (%s)" % (t["title"], t["id"]), session)
    if action == "complete_task":
        for t in tasks.get("tasks", []):
            if t.get("id") == act.get("id") or t.get("title") == act.get("title"):
                t["status"] = "done"
                t["done_ts"] = round(time.time(), 3)
                save_tasks(tasks)
                return _mirror_graph(run_id, act, "task completed: %s" % t["title"], session)
        return "task not found"
    if action == "todo.update":
        # 2026-12-13 (measured, sub_5f024099d4): the v2 dispatcher had NO
        # todo.update branch at all — the action fell through to "unknown
        # action" and the child could never advance its own plan.
        if not run_id:
            return "todo.update error: no run graph (run_id required)"
        steps = act.get("steps") or act.get("todos") or []
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except (TypeError, ValueError):
                steps = []
        if isinstance(steps, dict):
            steps = [steps]
        if not isinstance(steps, list) or not steps:
            return ('todo.update error: no steps received — send '
                    '{"action":"todo.update","steps":[{"id":"n1","status":"doing"}]}')
        graph = taskgraph.ensure(run_id, session_id=session)
        _nodes = taskgraph.plan_nodes(graph)
        changed, errors = [], []
        for step in steps:
            if not isinstance(step, dict):
                continue
            _ref = step.get("id") or step.get("label") or step.get("index")
            _nd = taskgraph.find(graph, node_id=step.get("id"),
                                 label=step.get("label"))
            if _nd is None and isinstance(step.get("index"), int):
                _nd = _nodes[step["index"]] if 0 <= step["index"] < len(_nodes) else None
            if _nd is None:
                errors.append("step %r not found" % (_ref,))
                continue
            _raw = str(step.get("status") or "").strip()
            status = taskgraph.normalize_status(_raw)
            ev = step.get("evidence")
            if not status and not (ev or step.get("sources") or step.get("reason")):
                errors.append("step %s: nothing to update — give a status or evidence"
                              % _nd["id"])
                continue
            try:
                if status == "done":
                    if not ev:
                        errors.append("step %s: refusing 'done' without evidence"
                                      % _nd["id"])
                        continue
                    _nd = taskgraph.complete_node(
                        graph, node_id=_nd["id"], evidence=ev,
                        source="model:todo.update doing→done",)
                elif status:
                    _nd = taskgraph.update_node(
                        graph, _nd["id"], status=status, evidence=ev,
                        reason=step.get("reason"), source="model:todo.update")
                else:
                    _nd = taskgraph.update_node(
                        graph, _nd["id"], evidence=ev, reason=step.get("reason"),
                        source="model:todo.update")
                changed.append(_nd)
            except (KeyError, ValueError) as e:
                errors.append("step %s: %s" % (_nd["id"], e))
        _out = "todo.update: %d/%d step(s) updated" % (len(changed), len(steps))
        if changed:
            _out += "\n" + "\n".join("- [%s] %s %s" % (n.get("status"), n["id"],
                                                       n.get("label"))
                                     for n in changed)
        if errors:
            _out += "\n! " + "\n! ".join(errors)
        return _out
    if action == "todo.write":
        # 2026-12-13 (measured, sub_5f024099d4): this branch was a STUB — it
        # answered "todo.write: graph updated" while creating NOTHING, so a v2
        # subagent's task list never existed and every later todo.update missed.
        # Create the real nodes on the run graph (same store the chat loop uses).
        if not run_id:
            return "todo.write error: no run graph (run_id required)"
        todos = act.get("todos") or act.get("steps") or []
        if isinstance(todos, str):
            try:
                todos = json.loads(todos)
            except (TypeError, ValueError):
                todos = []
        if isinstance(todos, dict):
            todos = [todos]
        if not isinstance(todos, list) or not todos:
            return ('todo.write error: no steps received — send '
                    '{"action":"todo.write","todos":[{"label":"...","deps":[]}]}')
        graph = taskgraph.ensure(run_id, session_id=session)
        made, errors = [], []
        for t in todos:
            if not isinstance(t, dict) or not str(t.get("label") or "").strip():
                errors.append("step %r: label required" % (t,))
                continue
            try:
                _nd = taskgraph.add_node(graph, str(t["label"])[:200],
                                         source="model:todo.write")
                made.append(_nd)
            except Exception as e:  # noqa: BLE001 — one bad step must not kill the list
                errors.append("step %r: %s" % (t.get("label"), e))
        # deps are resolved by label AFTER every node exists (a dep may name a
        # later step, so a first pass cannot link it).
        _by_label = {str(n.get("label") or ""): n["id"] for n in made}
        for t, _nd in zip([x for x in todos if isinstance(x, dict)], made):
            for dep in (t.get("deps") or []):
                _dep_id = _by_label.get(str(dep)) or (
                    dep if isinstance(dep, str) and dep.startswith("n") else None)
                if _dep_id:
                    try:
                        taskgraph.add_edge(graph, _dep_id, _nd["id"])
                    except Exception:  # noqa: BLE001 — a bad dep is not fatal
                        pass
        _out = "todo.write: %d step(s) created" % len(made)
        if made:
            _out += " (" + ", ".join("%s %s" % (n["id"], n.get("label"))
                                     for n in made[:8]) + ")"
        if errors:
            _out += "\n! " + "\n! ".join(errors)
        return _out
    if action == "subagent":
        # BUG-004 (2026-12-13): the schema documents `aim` as canonical
        # (subagent.py:17, architect.py:444 — "goal is a legacy alias") but the
        # parser only read `goal`/`detail`, so a brief using the documented
        # spelling was refused as "goal required". Accept aim first; the
        # refusal names the spellings the caller may use.
        goal = str(act.get("aim") or act.get("goal") or act.get("detail") or "").strip()
        if not goal:
            return "subagent error: aim/goal required (use 'aim', goal is a legacy alias)"
        from longrun.agent import subagent as _sub
        try:
            max_steps = int(act.get("max_steps", _sub.default_steps()))
        except (TypeError, ValueError):
            max_steps = _sub.default_steps()
        # Role + worktree hint ride through so the spawn guard can enforce
        # the worktree duty (fail-closed) on this path too.
        result = _sub.spawn(goal, parent_run_id=run_id, max_steps=max_steps,
                            model=act.get("model"), session=session,
                            on_event=on_event,
                            role=act.get("role"),
                            worktree=act.get("worktree"),
                            goal_mode=bool(act.get("goal_mode")),
                            depth=_sub.depth_of(run_id) + 1)
        if result.get("error"):
            return "subagent error: %s" % result["error"]
        if run_id:
            try:
                graph = taskgraph.ensure(run_id, session_id=session)
                taskgraph.add_node(graph, goal, source="subagent",
                                   child_run_id=result["run_id"])
            except Exception as e:  # noqa: BLE001 — linking must never break a run
                publish("graph.error", run=run_id, error=str(e))
        return "subagent spawned: %s (goal: %s, max_steps=%d)" % (
            result["subagent_id"], goal[:80], max_steps)
    if action == "note":
        publish("agent.note", text=str(act.get("detail") or act.get("title") or "")[:400])
        return "noted"
    return "unknown action"


def _mirror_graph(run_id, act, observation, session=None):
    """Mirror an applied action onto the run graph, with the observation as evidence."""
    if run_id:
        try:
            taskgraph.map_action(run_id, act, observation=observation, session_id=session)
        except Exception as e:  # noqa: BLE001 — mapping must never break a run
            publish("graph.error", run=run_id, error=str(e))
    return observation


def _agent_history(actions, limit=8):
    """JAG-348: the agent loop's OWN recent steps as text for the next iteration.

    The chat loop learned this the hard way (JAG-61): the observation produced at
    step N MUST be visible at step N+1, or the model re-derives everything, never
    learns a tool/subagent result, cannot correct a rejected action and loops
    forever. The agent loop rebuilt its messages from scratch every iteration and
    dropped every observation -> an open loop. This renders the recent history.
    """
    if not actions:
        return ""
    rows = []
    for a in actions[-limit:]:
        txt = (a.get("observation") or a.get("summary") or "").strip()
        rows.append("  %s. %s -> %s" % (a.get("i", "-"), a.get("action", "?"), txt[:300]))
    return ("\n\nYour previous steps (build on these; do NOT repeat a step that "
            "already failed):\n" + "\n".join(rows))


def agent_run(goal, max_steps=6, model=None, on_event=None, trace=None, run_state=None,
              workspace=None):
    """Sense-think-act loop. No shell, no filesystem writes except harness stores."""
    if on_event is None:
        on_event = lambda kind, **d: publish(kind, **d)
    model = model or default_model()
    # JAG-111: every run is abortable via /api/agent/control, and its id travels
    # in `agent.start` so the WebUI/app stop button can target it.
    st = run_state or api_v02.new_run(goal, model, max_steps)
    on_event("agent.start", goal=goal, max_steps=max_steps, run=st.id, model=model)
    if trace is None:
        trace = RunTrace("agent", goal=goal, model=model)
        trace.span("agent.start", goal=goal, max_steps=max_steps)
    trace_model = model
    llm_log = []

    def _llm(msgs, answer):
        trace.span("llm.step", model=trace_model)
        tin, tout = trace.llm_call(msgs, answer)
        llm_log.append((tin, tout))

    # v0.6: the run's FIRST action is a model-generated write_todos call, which
    # seeds the per-run task graph that the agent loop then advances.
    try:
        start_run_graph(trace.id, goal, None, model, on_event=on_event,
                        cancel=api_v02.cancel_of(st))
    except Exception as e:  # noqa: BLE001
        publish("graph.error", run=trace.id, error=str(e))

    actions = []
    aborted = False
    term = "completed"  # 478783d5c7f3: how the run ACTUALLY ended (finish / max_steps / error)
    rb = rules_context(ws=workspace)  # JAG-114/115: the agent loop honours the same rules
    mx = matrix_context(ws=workspace)  # JAG-497: …and the Matrix dynamic rules too
    from longrun.model import prompt as prompt_mod  # JAG-128A: prompt-map + capability in the agent loop too
    try:
        for i in range(max_steps):
            api_v02.checkpoint(st)  # JAG-111: honour pause / abort between steps
            sys = (prompt_mod.prompt_map_text() + "\n\n" + prompt_mod.capability_text()
                   + "\n\n" + system_prompt() + "\n\n" + self_summary()
                   + "\n\n" + prompt_mod.runtime_model_text(model=model)
                   + "\n\n" + AGENT_PROMPT
                   + "\n\n" + RULES_POLICY + ("\n" + rb if rb else "")
                   + ("\n\n" + mx if mx else ""))
            # JAG-276: the live task list rides in the user turn, not the system prompt.
            # JAG-348: ALSO carry the agent's own previous steps + observations, so the
            # model learns from a tool/subagent result and can correct a rejected action
            # instead of re-deriving the same mistake every iteration (open loop).
            msgs = [{"role": "system", "content": sys},
                    {"role": "user", "content": "Goal: %s (iteration %d/%d)\n\n%s%s"
                     % (goal, i + 1, max_steps, state_block(graph_key=trace.id),
                        _agent_history(actions))}]
            on_event("agent.iteration", i=i + 1, of=max_steps)
            # H6: the chat path coalesces per-token reasoning since JAG-265; this
            # loop forwarded every chunk as one event. Same owner, same config.
            _tc = _server().ThinkCoalescer(
                lambda ch, txt: on_event("agent.think", channel=ch, text=txt))
            try:
                answer, think = router_stream(msgs, model, _tc.feed,
                                               cancel=api_v02.cancel_of(st))
            finally:
                try:
                    _tc.flush()
                except Exception:  # noqa: BLE001 — a flush must not fail the step
                    pass
            _llm(msgs, answer + think)
            api_v02.checkpoint(st)  # JAG-932: never act on a cancelled half-stream
            act = normalize_action(extract_action_json(answer)) or {}
            if not isinstance(act, dict) or not act.get("action"):
                act = {"thought": answer[:200], "action": "note", "detail": answer[:400]}
            thought = str(act.get("thought", ""))[:400]
            action = act.get("action")
            on_event("agent.thought", i=i + 1, thought=thought, action=action)
            if action == "finish":
                # H5: same closure rule as the v2 loop — the harness appends the
                # failed calls it observed to the model's claim.
                summary = (api_v02.finish_summary(act)
                           + api_v02.run_evidence(trace=actions))
                on_event("agent.finish", summary=summary)
                actions.append({"i": i + 1, "thought": thought, "action": "finish", "summary": summary})
                st.status = "done"
                st.summary = summary
                break
            try:
                obs = apply_agent_action(act, run_id=trace.id, on_event=on_event)
            except Exception as _lane_exc:  # noqa: BLE001 — a lane failure never ends the run
                # `st.session` is the chat session that owns this run; `trace.id`
                # is the RUN id, which no session subscriber listens on — using it
                # published the failure into the void.
                obs = _lane_failure({"id": getattr(st, "session", None)},
                                    on_event, str(action or "action"), _lane_exc)
            trace.span("agent.action", i=i + 1, action=action, observation=obs)
            on_event("agent.observation", i=i + 1, observation=obs)
            actions.append({"i": i + 1, "thought": thought, "action": action, "observation": obs})
        else:
            summary = api_v02.max_steps_summary(max_steps, trace.id)
            term = "max_steps"
            on_event("agent.finish", summary=summary, termination=term)
            actions.append({"action": "finish", "summary": summary})
            st.status = "done"
            st.summary = summary
            st.termination = term
    except api_v02.AbortRun:
        aborted = True
        summary = "aborted by operator"
        on_event("agent.aborted", run=st.id)
        on_event("agent.finish", summary=summary)
        actions.append({"action": "finish", "summary": summary})
        st.status = "aborted"
        st.summary = summary
    except Exception as _exc:  # noqa: BLE001 — JAG-431r4b: a non-abort crash
                # used to leak past this point, leaving `st.status = "running"`
                # forever (the WebUI/control deck then showed a stuck run until
                # manual /api/agent/control). Always finalize the RunState.
        aborted = False
        term = "error"
        summary = "agent crashed: %s" % _exc
        try:
            publish("graph.error", run=trace.id, what="agent.crash", error=str(_exc))
        except Exception:  # noqa: BLE001 — status/summary are finalised below; graph.error is best-effort
            pass
        on_event("agent.finish", summary=summary)
        actions.append({"action": "finish", "summary": summary})
        st.status = "error"
        st.summary = summary
        st.termination = term
    st.trace = actions
    # JAG-462: an ABORTED run must NOT be "finalized". `finish_run_graph` closes every
    # OPEN node as `done` with a fabricated "run completed" evidence string — so
    # pressing Stop marked the remaining work as DONE with a fake claim. Only a run
    # that actually reached its end may finalize.
    if not aborted:
        finish_run_graph(trace.id, None, goal, on_event=on_event, termination=term)
    trace.finish("aborted" if aborted else "done")
    return {"goal": goal, "model": model, "trace": actions, "run_id": trace.id,
            "aborted": aborted}


# JAG-380: this module and `server.py` are mutually dependent — `server` re-exports
# the agent entry points THIS module defines, and this module reads the server's
# app-level names. A top-level `from longrun.core import server` made the pair
# order-dependent: `import longrun.agent.agent` FIRST (a plugin, a test, `forge.py`)
# raised `ImportError: cannot import name 'SYSTEM_PROMPT' from partially initialized
# module` — measured 2026-11-25 while probing the rules collector.
#
# Design decoupling: the edge is now LAZY — the same idiom `server.__getattr__`
# uses for its `httpapi` re-exports. `_server()` resolves the module on first use,
# so neither import order reaches a partially initialized module and the eager
# `agent <-> server` cycle is gone. Reads still go through the LIVE module object,
# so test monkeypatches on `server.<name>` keep taking effect.
def _server():
    """The `longrun.core.server` module, resolved lazily (see the note above)."""
    from longrun.core import server
    return server
