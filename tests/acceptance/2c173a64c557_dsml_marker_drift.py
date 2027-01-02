#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the DSML marker drift that made the harness tell a LIE (A8 "Master", 2026-11-21).) — pins wording/structure/call-shape in agent; drift reddens it with the behaviour intact
"""2c173a64c557 — the DSML marker drift that made the harness tell a LIE (A8 "Master", 2026-11-21).

Operator: *"it was not true that the harness was saying in that case A8 master, why it
said so? fix, after diagnosis"*. The model drifted its native markup: it wrote a stray
`>` right after the marker and/or DOUBLED the marker before the tag name
(``<|DSML|> invoke name="tool">``, ``<|DSML|> <|DSML|> parameter name="tool">``), and it
closed a parameter with the marker ALONE (``python.run|DSML|>``, no `</`).

Every tag regex required the name right after the marker (``<|DSML| invoke``), so it saw
no `<invoke>`/`<parameter>`, `_dsml_action` returned None, and the loop told the model
"it named no tool the harness can run" — FALSE: the reply named a real tool
(`python.run`, a registered tool). The regexes now accept the drifted prefix and the bare
close, and the retry note says the truth ("could not parse").

Deterministic: source strings, no server, no model, no network.
Run: python3 tests/acceptance/2c173a64c557_dsml_marker_drift.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1241-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401 — resolve the agent<->server import cycle
from longrun.agent import agent as A  # noqa: E402
from longrun.model import rllm as R  # noqa: E402
from longrun.util import textkit as TK  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


B = "\uff5c"                 # the full-width bar
M = B + B + "DSML" + B + B   # the `<|DSML|>` marker token


def act(text):
    return A.extract_action(text)


# ── A: the EXACT drifted reply (stray `>` after the marker + DOUBLED marker) ──
DRIFT = ("<" + M + " calls>\n" + "<" + M + ">\n"
         "<" + M + "> invoke name=\"tool\">\n"
         "<" + M + "> <" + M + "> parameter name=\"tool\">python.run</" + M + "></" + M + ">\n"
         "<" + M + "> <" + M + "> parameter name=\"args\" string=\"false\">{\"code\": \"print(1)\"}</" + M + "></" + M + ">\n"
         "</" + M + "></" + M + ">\n" + "</" + M + "></" + M + "> calls>")
_a = act(DRIFT)
check("A1 the drifted markup is still recognised as DSML", A._looks_like_dsml(DRIFT))
check("A2 it parses to the tool it NAMES (python.run) — NOT None",
      isinstance(_a, dict) and _a.get("tool") == "python.run", _a)
check("A3 ... with its arguments decoded",
      isinstance(_a, dict) and (_a.get("args") or {}).get("code") == "print(1)",
      (_a or {}).get("args"))

# ── B: the BARE marker close (no `</`) variant ───────────────────────────────
BARE = ("<" + M + " calls>\n" + "<" + M + ">\n"
        "<" + M + "> <" + M + "> parameter name=\"tool\">python.run" + M + ">\n"
        "<" + M + "> <" + M + "> parameter name=\"args\" string=\"false\">{\"code\": \"x\"}" + M + ">\n"
        "</" + M + "></" + M + ">")
_b = act(BARE)
check("B1 a parameter closed by the bare marker still names the tool",
      isinstance(_b, dict) and _b.get("tool") == "python.run", _b)
check("B2 ... with a clean value (the markup is not part of the arg)",
      isinstance(_b, dict) and (_b.get("args") or {}).get("code") == "x", (_b or {}).get("args"))

# ── C: the ORIGINAL working dialect is unchanged (regression guard) ──────────
OK = ("<" + M + " calls>\n"
      "<" + M + " invoke name=\"tool\">\n"
      "<" + M + " parameter name=\"tool\">shell.exec</" + M + " parameter>\n"
      "<" + M + " parameter name=\"args\" string=\"false\">{\"command\": \"ls\"}</" + M + " parameter>\n"
      "</" + M + " invoke>\n</" + M + " calls>")
_c = act(OK)
check("C1 the original working dialect still parses (no regression)",
      isinstance(_c, dict) and _c.get("tool") == "shell.exec", _c)

# ── D: the retry note no longer claims the falsehood ─────────────────────────
_SRC = open(os.path.join(REPO, "src", "longrun", "agent", "agent.py"), encoding="utf-8").read()
check("D1 the retry says it could not PARSE (not the false 'named no tool')",
      "the harness could not parse into a tool call" in _SRC
      and "named no tool the harness can run" not in _SRC)

# ── E: the 2026-11-29 drift — a ZERO-WIDTH space INSIDE the marker ────────────
# Live Telegram session: the model wrote `<｜\u200bDSML｜ invoke …>` (a U+200B
# between the full-width bar and the token). `\s` never matches U+200B, so
# `is_dsml` was False for a real call, `_dsml_action` returned None and every such
# reply was rejected — the harness re-drove the model, 37 `retry` injections in 24 h.
Z = "\u200b"                    # the zero-width space the model inserts
ZM = B + Z + "DSML" + B         # `<｜\u200bDSML｜` — the exact live token
ZW = ("<" + ZM + " calls>\n"
      "<" + ZM + " invoke name=\"shell.exec\">\n"
      "<" + ZM + " parameter name=\"command\" string=\"true\">ls</" + ZM + " parameter>\n"
      "</" + ZM + " invoke>\n</" + ZM + " calls>")
_e = act(ZW)
check("E1 the zero-width marker is recognised as DSML", A._looks_like_dsml(ZW))
check("E2 ... and parses to the tool it names (shell.exec) — NOT None",
      isinstance(_e, dict) and _e.get("tool") == "shell.exec", _e)
check("E3 ... with its argument intact",
      isinstance(_e, dict) and (_e.get("args") or {}).get("command") == "ls",
      (_e or {}).get("args"))

# ── F: the 2026-11-29 self-priming loop — the model was re-fed its OWN markup ─
# Live `telegram` session: 135 of 253 model-facing messages carried the marker and
# EVERY turn re-sent them (`assemble_turn` → `context_engine.build` → `compact`
# dropped 0), so a rejected native-markup reply re-primed the model and the retry
# storm never converged (70 junk replies, 25 relayed retry notes). The fix redacts
# the marker on every path that writes a rejected reply back into the model's
# context. `redact_dsml` is the ONE owner of that rule.
EMPTY = "<" + ZM + " calls>\n<" + ZM + " calls>"   # the empty-marker reply (no <invoke>)
check("F1 the EMPTY marker (no <invoke>) is still recognised as DSML",
      A._looks_like_dsml(EMPTY))
_R = TK.redact_dsml(EMPTY)
check("F2 ... and redact_dsml replaces it with the neutral placeholder",
      _R == TK.REDACTED_DSML and Z not in _R, _R)
check("F3 ... the placeholder carries no marker (redact is idempotent)",
      TK.redact_dsml(_R) == _R and not A._looks_like_dsml(_R), _R)
check("F4 prose is returned UNCHANGED by redact_dsml",
      TK.redact_dsml("hello there") == "hello there")
check("F5 the DSML retry note no longer echoes the raw markup back",
      'redact_dsml(str(answer or "")).strip() + "\\n"' in _SRC
      and r'str(answer or "").strip()[:240] + "\n"' not in _SRC)
check("F6 the transcript persistence redacts ASSISTANT turns only (user verbatim)",
      'if _m.get("role") == "assistant" and isinstance(_c, str):' in _SRC
      and '_c = redact_dsml(_c)' in _SRC
      and "content=redact_dsml(_c) if isinstance(_c, str) else _c" not in _SRC)

# ── G: the READ side — the provider payload never carries assistant markup ───
# The write side cleans NEW turns, but the session already held 135 markup
# messages (compaction drops nothing under budget), so the model kept reading its
# own junk. `completion_body` is the ONE place the provider payload is built
# (JAG-111), so the invariant lives there: redact assistant content, pass a `user`
# OBSERVATION verbatim (a file dump may legitimately quote the marker).
_body = R.completion_body("m", [
    {"role": "assistant", "content": EMPTY},
    {"role": "user", "content": "OBS " + ZM},
    {"role": "assistant", "content": "a normal answer"},
], stream=False)
_msgs = _body["messages"]
check("G1 the provider payload replaces assistant markup with the placeholder",
      _msgs[0]["content"] == TK.REDACTED_DSML, _msgs[0]["content"])
check("G2 ... but a user OBSERVATION containing markup is passed VERBATIM",
      _msgs[1]["content"] == "OBS " + ZM, _msgs[1]["content"])
check("G3 ... and a normal assistant answer is untouched",
      _msgs[2]["content"] == "a normal answer", _msgs[2]["content"])

print("\n---\nv1241: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
