#!/usr/bin/env python3
"""v1450 — an action survives a DOUBLED `</json>` and a doubly-wrapped envelope.

Two lowest-level defects met in session `architect` (2026-12-01) and ended a turn
the operator read as "incorrect tool usage thrown in chat, then an abrupt stop":

  * the model emitted its closing tag TWICE —
    `<json>\\n{"action":"tool","tool":"agent.get","args":{…}}\\n</json>\\n</json>`.
    `_TAIL_ONLY` accepted a SINGLE optional `</json>`, so the trailing second one made
    the message look like it did not END on the JSON: `tail_json_spans` saw no call,
    `extract_action_json` returned None, the final `agent.get` never ran and the turn
    stopped on a bare harness note. (The single `</json>` case was fixed 2026-11-27 in
    v1319; this is the same drift one glyph further.)

  * the model wrapped its OWN valid call one envelope too deep —
    `{"action":"tool","tool":"tool","args":{"action":"shell.exec","args":{…}}}`.
    `_normalize_action` unwrapped `tool:"<harness-action>"` but not `tool:"tool"`, so
    the call named no tool and the harness echoed "That was not a valid action" back
    into the chat.

Deterministic: no model, no network. Run:
    python3 tests/acceptance/v1450_doubled_json_close_and_double_wrap.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import textkit as TK   # noqa: E402
from longrun.agent import agent as A     # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


# ── A · the doubled `</json>` footer ───────────────────────────────────────
DOUBLED = ('<json>\n{"action":"tool","tool":"agent.get","args":{"agent":"A48"}}\n'
           '</json>\n</json>')
check("A1 extract_action_json reads the call behind a doubled </json>",
      (TK.extract_action_json(DOUBLED) or {}).get("tool") == "agent.get",
      TK.extract_action_json(DOUBLED))
check("A2 _extract_action returns the ACTION (so the call RUNS)",
      (A._extract_action(DOUBLED) or {}).get("tool") == "agent.get",
      A._extract_action(DOUBLED))
check("A3 _looks_like_json_action treats it as machine text, not prose",
      A._looks_like_json_action(DOUBLED) is True)
check("A4 a tripled closer is tolerated too",
      (A._extract_action(DOUBLED + "\n</json>") or {}).get("tool") == "agent.get",
      A._extract_action(DOUBLED + "\n</json>"))
BATCH = ('<json>\n{"action":"batch","calls":[{"tool":"agent.get","args":{"agent":"A52"}},'
         '{"tool":"agent.list","args":{"team":"T8"}}]}\n</json>\n</json>')
check("A5 the doubled close does not hide a batch",
      (A._extract_action(BATCH) or {}).get("action") == "batch",
      A._extract_action(BATCH))

# ── B · the single `</json>` case must stay green (v1319 regression) ───────
SINGLE = ('<json>\n{"action":"tool","tool":"shell.exec","args":{"command":"echo hi"}}\n'
          '</json>')
check("B1 the single-</json> case still parses",
      (TK.extract_action_json(SINGLE) or {}).get("tool") == "shell.exec")

# ── C · the doubly-wrapped tool call ───────────────────────────────────────
WRAPPED2 = {"action": "tool", "tool": "tool",
            "args": {"action": "shell.exec", "args": {"command": "ls"}}}
out = A._normalize_action(WRAPPED2)
check("C1 tool:'tool' with a nested call unwraps to the real tool",
      out.get("action") == "tool" and out.get("tool") == "shell.exec"
      and out.get("args") == {"command": "ls"}, out)
check("C2 the same shape through the agent extractor",
      (A._extract_action('{"action":"tool","tool":"tool","args":'
                         '{"action":"shell.exec","args":{"command":"ls"}}}')
       or {}).get("tool") == "shell.exec")

# ── D · guards: nothing else may change ────────────────────────────────────
LEGIT = {"action": "tool", "tool": "fs.write",
         "args": {"path": "x", "content": "y"}}
check("D1 a well-formed tool call is returned UNCHANGED",
      A._normalize_action(dict(LEGIT)) == LEGIT, A._normalize_action(dict(LEGIT)))
check("D2 tool:'tool' with no recoverable inner call is left for the retry note",
      A._normalize_action({"action": "tool", "tool": "tool",
                           "args": {"arguments": "true"}}) .get("tool") == "tool")

# ── E · the retry note for a MARKUP reply names the situation, not a marker ─
# `is_tool_markup` true while `is_dsml` false, so the dedicated markup branch did
# NOT fire and `_rejected_reply_note` used to quote the opaque REDACTED_DSML marker.
MARKUP = ('<tool_call><function=fs.write>'
          '<parameter name="path">x</parameter></function></tool_call>')
check("E0 the sample is tool-markup but not DSML (the routing that bit us)",
      TK.is_tool_markup(MARKUP) and not TK.is_dsml(MARKUP))
_note = A._rejected_reply_note(MARKUP)
check("E1 the markup reply gets the actionable note, not the opaque marker",
      "could not parse into a tool call" in _note
      and TK.REDACTED_DSML not in _note, _note)
check("E2 a normal invalid-JSON reply still gets the quoting note",
      "could not be executed" in A._rejected_reply_note("Here is {not:json"))

# ── F · the classifier must not go BLIND when the parser does ──────────────
# The classifier and the parser used to share `_TAIL_ONLY`: a wrapper the parser
# could not read was also called prose, so the envelope was shipped as the ANSWER
# with no retry note. A `<json>`-wrapped object is machine text whatever the footer.
JUNK = ('<json>{"action":"tool","tool":"fs.read","args":{"path":"x"}} '
        'garbage</json>')
check("F0 the parser still refuses the junk tail (so the net is what saves it)",
      A._extract_action(JUNK) is None, A._extract_action(JUNK))
check("F1 the classifier flags it as machine text (a note is produced, not the answer)",
      A._looks_like_json_action(JUNK) is True)
check("F2 prose that merely MENTIONS the wrapper stays prose",
      A._looks_like_json_action(
          'The model wrote <json>{"tool":"fs.read"}</json> as its envelope.') is False)
check("F3 the retry note names the UNBALANCED wrapper",
      "unbalanced" in A._rejected_reply_note(DOUBLED), A._rejected_reply_note(DOUBLED))

# ── G · the wrapper NAME drifts too (`<action>…</action>`) ─────────────────
# Session 5033e643711a ("Master"): the model wrapped its action in `<action>` instead
# of `<json>`. Only `</json>` was accepted, so the envelope was shipped as the ANSWER
# and the turn stopped — the SAME failure as the doubled `</json>`, one name further.
WRAP_ACTION = ('<action>{"action":"todo.write","todos":['
               '{"label":"Assign A9","deps":[],"parent":null}]}</action>')
check("G0 a `<action>`-wrapped object PARSES as the action",
      (A._extract_action(WRAP_ACTION) or {}).get("action") == "todo.write",
      A._extract_action(WRAP_ACTION))
check("G1 the classifier flags `<action>`-wrapped machine text",
      A._looks_like_json_action(WRAP_ACTION) is True)
check("G2 the legacy `<action>NAME</action>{json}` dialect still parses",
      (A._extract_action('<action>batch</action>{"action":"batch","calls":[]}')
       or {}).get("action") == "batch")
check("G3 a bare action object is unchanged (no regression)",
      (A._extract_action('{"action":"tool","tool":"fs.read","args":{"path":"x"}}')
       or {}).get("tool") == "fs.read")

# ── H · a stray leading `<` and a stray trailing `}` (session b7329cccf94c, A54) ──
# The model closed the object with ONE brace too many and prefixed it with a bare `<`,
# so the balanced object no longer ENDED the message: it was painted in the chat.
STRAY_LEAD = '<{"action":"tool","tool":"fs.read","args":{"path":"x"}}'
EXTRA_CLOSE = '{"action":"tool","tool":"fs.read","args":{"path":"x"}}}'
check("H0 a stray leading `<` still PARSES (the call runs)",
      (A._extract_action(STRAY_LEAD) or {}).get("tool") == "fs.read",
      A._extract_action(STRAY_LEAD))
check("H1 a stray trailing `}` still PARSES",
      (A._extract_action(EXTRA_CLOSE) or {}).get("tool") == "fs.read",
      A._extract_action(EXTRA_CLOSE))
check("H2 stray `<` + stray `}` together still PARSE",
      (A._extract_action('<{"action":"batch","calls":[]}}') or {}).get("action") == "batch",
      A._extract_action('<{"action":"batch","calls":[]}}'))
check("H3 the classifier flags the stray-`<` shape as machine text",
      A._looks_like_json_action(STRAY_LEAD) is True)
check("H4 a quotaless PROSE mention of a call stays prose (guard intact)",
      A._looks_like_json_action(
          'The model wrote <json>{"tool":"fs.read"}</json> as its envelope.') is False)

# ── I · a `}`-wrapped stray closer BEFORE the `</json>` footer (architect) ────
# Session `architect` (2026-12-05): the model emitted BOTH a `<json>` wrapper AND a
# stray trailing brace, the brace BEFORE the footer (`…]}}\n</json>`). The tail grammar
# was ORDERED (tags, then punctuation), so `</json>}` matched but `}</json>` did not —
# the call went invisible and the turn spent THREE rounds re-emitting it.
H_STRAY_FOOTER = ('<json>\n{"action":"batch","calls":[{"tool":"fs.read","args":'
                  '{"path":"x"}}]}}\n</json>')
check("I1 a wrapped action with a stray `}` before `</json>` still PARSES",
      (A._extract_action(H_STRAY_FOOTER) or {}).get("action") == "batch",
      A._extract_action(H_STRAY_FOOTER))
check("I2 the classifier flags that shape as machine text",
      A._looks_like_json_action(H_STRAY_FOOTER) is True)
check("I3 the junk-tail guard still holds (garbage after the value is prose)",
      A._extract_action('<json>{"action":"tool","tool":"fs.read","args":'
                        '{"path":"x"}} garbage</json>') is None)

print("\n---")
print("v1450: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
