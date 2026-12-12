#!/usr/bin/env python3
"""A goal delivered by a TOOL runs as a real goal turn, and the chat closes cleanly.

Measured 2026-12-12 (operator: "the chat webui doesnt go on after goal verification"):
`sessions.goal` claims it "delivers `/goal <objective>` into that session so its
next turn runs the evidence-backed goal loop". It does not. The delivery walks

    tools.py:4325   payload = "/goal " + objective
    inbox.deliver -> inbox._turn -> orbit.dispatch_message
    orbit/api.py:46  return _ORCH.dispatch([session], message, mode="chat")
    orbit/orchestrator.py:88  srv.chat_stream_gen(sess, goal, model, None,
                                  autonomous=(mode == "goal"))     # no goal_mode=!
    httpapi.py:1164  def chat_stream_gen(..., goal_mode=False, ...)

so `goal_mode` is False at every hop and the turn is an ORDINARY chat turn: no
`goal.*` event, no durable record, no independent verification, no
`goal_reached`/`goal_unverified` stop. The operator sees a normal DONE.

The same file pins the OTHER half of the complaint: whatever a goal turn decides,
the chat must always receive a TERMINAL frame, because a missing one leaves the
WebUI stuck in run mode until a manual reload (fixed for the worker path by
06814cf0; this pin keeps it honest for the dispatched path).

Pure-source assertions: no server, no network, no model call.
"""
import ast
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.normpath(os.path.join(HERE, "..", "..", "src", "longrun"))

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (("  :: " + str(detail)) if detail and not cond else ""))


def read(rel):
    with open(os.path.join(SRC, rel), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- the defect
def test_b1_dispatch_message_can_carry_goal_mode():
    """`dispatch_message` must be ABLE to start a goal turn.

    `mode="chat"` hardcoded made every tool-delivered goal an ordinary turn.
    The function must accept the mode, and the inbox path that delivers `/goal`
    must ask for it.
    """
    src = read("orbit/api.py")
    tree = ast.parse(src)
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "dispatch_message"), None)
    check("B1a dispatch_message exists", fn is not None)
    if fn is None:
        return
    args = [a.arg for a in fn.args.args] + [a.arg for a in fn.args.kwonlyargs]
    check("B1b dispatch_message accepts a mode", "mode" in args, args)
    # The hardcoded mode must be gone: no `mode="chat"` literal inside the call.
    body = ast.get_source_segment(src, fn) or ""
    check("B1c the mode is not hardcoded to 'chat'",
          not re.search(r'mode\s*=\s*["\']chat["\']', body), body.strip()[:200])


def test_b2_the_gen_call_passes_goal_mode():
    """`orchestrator._run` must pass `goal_mode=` to `chat_stream_gen`.

    `autonomous=(mode == "goal")` alone is NOT goal mode: `goal_mode` is the
    parameter the loop reads (`if goal_mode:` gates the goal arm of
    keepgoing.decide, `_goal_end`, the drift guard and the supervisor).
    """
    src = read("orbit/orchestrator.py")
    check("B2a chat_stream_gen is called", "chat_stream_gen(" in src)
    call = src[src.index("chat_stream_gen("):]
    call = call[:call.index(")") + 1]
    check("B2b the call passes goal_mode=", "goal_mode=" in call, call)
    # The VALUE must be derived from the dispatch mode, directly or through a
    # local bound to it (`_goal = (mode == "goal")` … `goal_mode=_goal`): the
    # defect was a MISSING argument, not a particular spelling.
    derived = re.search(r'goal_mode\s*=\s*\(?\s*mode\s*==\s*["\']goal["\']', call)
    if not derived:
        # a local bound to the mode, then handed to the call: `_g = (mode == "goal")`
        for _m in re.finditer(r'(\w+)\s*=\s*\(?\s*mode\s*==\s*["\']goal["\']', src):
            if re.search(r'goal_mode\s*=\s*%s\b' % re.escape(_m.group(1)), call):
                derived = _m
                break
    check("B2c goal_mode follows the dispatch mode", derived is not None, call)


def test_b3_chat_stream_gen_default_is_unchanged():
    """The default stays False: a plain turn must never become a goal turn."""
    src = read("core/httpapi.py")
    m = re.search(r"def chat_stream_gen\([^)]*\).*?:", src, re.S)
    check("B3a chat_stream_gen found", m is not None)
    if m:
        check("B3b goal_mode defaults to False",
              re.search(r"goal_mode\s*=\s*False", m.group(0)) is not None, m.group(0)[:300])


def test_b4_goal_stop_reasons_exist_and_are_typed():
    """The verdict of a goal turn must be a TYPED reason the footer can print."""
    src = read("plan/keepgoing.py")
    for reason in ("goal_reached", "goal_unverified"):
        check("B4 %s is emitted" % reason, ('"%s"' % reason) in src)


def test_b5_terminal_frame_is_unconditional():
    """The worker publishes `chat.stream.end` with NO condition on turn_id.

    06814cf0: the frame was published only when `turn_id` was set; with none,
    nothing closed the live stream and the page stayed in run mode until a
    reload (the operator's own words). The publish must not sit behind an `if`
    that can be False for a normal turn.
    """
    src = read("core/httpapi.py")
    check("B5a chat.stream.end is published", '"chat.stream.end"' in src)
    idx = src.index('"chat.stream.end"')
    window = src[max(0, idx - 900):idx]
    # the publish must be at the same indentation as its surrounding statements,
    # i.e. not nested inside an `if turn_id` guard introduced after the fix
    tail = window.splitlines()[-6:]
    joined = "\n".join(tail)
    check("B5b the publish is not guarded by an if/else on a truthy turn_id",
          not re.search(r"if\s+turn_id\s*:\s*$", joined.strip().splitlines()[-1:] and joined or ""),
          joined[-300:])
    check("B5c turn_id is only used to ENRICH the frame",
          "(({\"turn_id\": turn_id}) if turn_id else {})" in src
          or 'if turn_id else {}' in src)


test_b1_dispatch_message_can_carry_goal_mode()
test_b2_the_gen_call_passes_goal_mode()
test_b3_chat_stream_gen_default_is_unchanged()
test_b4_goal_stop_reasons_exist_and_are_typed()
test_b5_terminal_frame_is_unconditional()

print("\n%d PASS / %d FAIL" % (len(PASS), len(FAIL)))
raise SystemExit(0 if not FAIL else 1)
