#!/usr/bin/env python3
"""e52ff67e4f2d — retrieval query is the user's own request, never the augmented message

WHY: `agent.assemble_turn` builds the SENT user message by appending per-turn
harness blocks (`user_turn_context`: matched skills, the memory index, the live
task list, the meter, the env card) and passed that built string to
`context_engine.build` as `message`. `build` derived the retrieval query from
`message`, so memories were ranked against the user's question PLUS the memory
index PLUS ~12 KB of harness text — circular (the selected index re-enters the
query) and noisy. The meter/preview path retrieves on the RAW message
(`httpapi.context_usage` passes `retrieve_memory=False`; `preview` retrieves with
`message`), so the two surfaces disagreed about "the retrieval query".

Contract:
  A  `context_engine.build` accepts a `query` and ranks on it, defaulting to
     `message` (backward-compatible);
  B  `agent.assemble_turn` passes the user's OWN request (post skill-slash,
     before the harness blocks), so the appended block never reaches `retrieve()`;
  C  the SENT message still carries the appended block (the fix must not drop it).

Deterministic: no model, no network, no server.
Run: python3 tests/acceptance/e52ff67e4f2d_retrieval_query_is_the_user_s_own_request_never_the_augmented_message.py
"""
import inspect
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-e52ff6-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_EDITS_DIR"] = os.path.join(TMP, "edits")
os.environ["LONGRUN_RUNS_DIR"] = os.path.join(TMP, "runs")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_GRAPH_DIR"] = os.path.join(TMP, "graphs")
os.environ["LONGRUN_PROJECTS_DIR"] = os.path.join(TMP, "projects")
for _d in ("cfg", "sessions", "edits", "runs", "data", "graphs", "projects"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server                # noqa: E402,F401 — breaks the import cycle
from longrun.agent import agent                # noqa: E402
from longrun.model import context_engine       # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


QUESTION = "walnut quokka question"
MARKER = "HARNESSBLOCKMARKER"          # only ever produced by the per-turn block
BLOCK = MARKER + " — a harness per-turn block that must never be a retrieval query\n"

_cap = {}
_orig_retrieve = context_engine.retrieve
context_engine.retrieve = lambda query, workspace=None: (_cap.__setitem__("query", query) or [])

# ---- A: build ranks on `query`, defaulting to `message` ---------------------
check("A1 build exposes a `query` parameter",
      "query" in inspect.signature(context_engine.build).parameters)
try:
    _msgs, _st = context_engine.build("SYS", [], QUESTION + "\n\n" + BLOCK,
                                      query=QUESTION)
except TypeError as _e:            # pre-fix tree: no `query` kwarg
    _st = {}
    check("A2 build with `query` ranks on it (not the augmented message)", False, repr(_e))
else:
    check("A2 build with `query` ranks on it (not the augmented message)",
          _cap.get("query") == QUESTION, repr(_cap.get("query")))
check("A3 build's stats report the raw query",
      (_st or {}).get("retrieval_query") == QUESTION, repr((_st or {}).get("retrieval_query")))
_cap.clear()
_msgs2, _st2 = context_engine.build("SYS", [], "onlymessage")
check("A4 without `query`, build falls back to `message` (backward-compatible)",
      _cap.get("query") == "onlymessage", repr(_cap.get("query")))

# ---- B: assemble_turn passes the user's OWN request ------------------------
_orig_utc = agent.user_turn_context
agent.user_turn_context = lambda **kw: BLOCK
try:
    _cap.clear()
    sess = {"id": "e52ff67e4f2d", "messages": [], "created": 1.0,
            "workspace": os.path.join(TMP, "ws")}
    os.makedirs(sess["workspace"], exist_ok=True)
    msgs, _stats = agent.assemble_turn(sess, QUESTION, tool_ctx={})
finally:
    agent.user_turn_context = _orig_utc
    context_engine.retrieve = _orig_retrieve

_last = msgs[-1] if msgs else {}
_cq = _cap.get("query") or ""
check("B1 assemble_turn ranks on the user's request",
      QUESTION in _cq, repr(_cq[:120]))
check("B2 the appended harness block never reaches retrieve()",
      MARKER not in _cq, repr(_cq[:200]))

# ---- C: the block is still SENT (the fix must not drop it) ------------------
check("C1 the last wire message is the user turn", _last.get("role") == "user")
check("C2 it still carries the user's own words first",
      (_last.get("content") or "").startswith(QUESTION), repr((_last.get("content") or "")[:60]))
check("C3 it still carries the harness block",
      MARKER in (_last.get("content") or ""))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
