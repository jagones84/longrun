#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (harness actions are discoverable and their payload is taught) — pins wording/structure/call-shape in source/config text read by the pin; drift reddens it with the behaviour intact
"""c5da04c31a01 — harness actions are discoverable and their payload is taught
(2026-12-13).

Two operator screenshots:
  * img1 — a session looped `todo.update {"steps":[]}`: the model was never TOLD
    that `steps` is required, because `todo.*` are HARNESS ACTIONS (applied by the
    agent loop) that have no REGISTRY schema, so `_empty_required` returned () and
    `_offer_native_schema` had nothing to offer.
  * img2 — `self.tools {query:"browser reload page window refresh tab"}` found
    nothing: there was NO tool to reload the operator's WebUI page.

This pins the fixes: a harness action resolves with its REQUIRED payload, a QUERY
reaches it, and `webui.reload` is a real registry tool that publishes the feed
event the page obeys.

Run: python3 tests/acceptance/c5da04c31a01_harness_actions_are_discoverable_and_their_payload_is_taught_todo_update_steps_and_webui_reload_is_a_registry_tool.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-harness-actions-")
for _key in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "DATA_DIR", "THREADS_DIR", "COSTS_DIR", "MEMORY_DIR"):
    os.environ["LONGRUN_" + _key] = os.path.join(TMP, _key)
    os.makedirs(os.environ["LONGRUN_" + _key], exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agent as A            # noqa: E402
from longrun.tools import diag as D             # noqa: E402
from longrun.tools import registry as R         # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


# ---- 1. the harness action's REQUIRED payload is known ---------------------
check("_empty_required knows todo.update needs `steps`",
      A._empty_required("todo.update") == (("steps", "array"),),
      A._empty_required("todo.update"))
check("todo.write needs `todos`", A._empty_required("todo.write") == (("todos", "array"),))
check("todo.replan needs nothing", A._empty_required("todo.replan") == ())
sch = A._harness_action_openai("todo.update")
check("the native schema of todo.update REQUIRES steps",
      bool(sch) and sch["function"]["parameters"]["required"] == ["steps"], sch)
check("... and it is offered only for a harness action",
      A._harness_action_openai("fs.read") is None)

# ---- 2. a QUERY reaches the harness action (img1) --------------------------
q = D.tools_report(query="update todos")
check("query 'update todos' finds todo.update", "todo.update" in (q.get("tools") or {}),
      list(q.get("tools") or {}))
check("query 'todo write' finds todo.write", "todo.write" in (D.tools_report(query="todo write").get("tools") or {}))

# ---- 3. webui.reload is a REGISTRY tool reached by a plain query (img2) ----
rows = {t.get("name") for t in R.catalog()}
check("webui.reload is in the catalog", "webui.reload" in rows)
check("the agent may run webui.reload", R.classify("webui.reload", {})[0] == "auto",
      R.classify("webui.reload", {}))
r2 = D.tools_report(query="browser reload page window refresh tab")
check("query 'browser reload page …' finds webui.reload",
      "webui.reload" in (r2.get("tools") or {}), list(r2.get("tools") or {})[:8])
local = R.local_schema("webui.reload") or {}
check("webui.reload needs no required argument", not (local.get("required") or []))

# ---- 4. the tool PUBLISHES the feed event the page obeys -------------------
from longrun.core import server as _srv        # noqa: E402
published = []
_orig = _srv.publish
_srv.publish = lambda kind, **data: published.append((kind, data))
try:
    from longrun.tools.promoted.webui import execute as _webui_exec
    res = _webui_exec({"note": "new build"}, run_id="s1")
finally:
    _srv.publish = _orig
check("webui.reload publishes `webui.reload` on the feed",
      res.get("ok") and published and published[0][0] == "webui.reload",
      (res, published))

# ---- 5. the frontend listens LIVE (never on backlog replay) ----------------
feed = open(os.path.join(REPO, "webui", "assets", "app", "15-feed.js"),
            encoding="utf-8").read()
check("the page subscribes to webui.reload",
      'es.addEventListener("webui.reload"' in feed)
check("webui.reload reloads the page",
      "location.reload()" in feed.split('es.addEventListener("webui.reload"')[1][:400])
check("webui.reload is NOT in the backlog-replayed refresh table (no reload loop)",
      '"webui.reload":' not in feed.split("_FEED_REFRESH = {")[1].split("};")[0]
      if "_FEED_REFRESH = {" in feed else True)

# ---- 6. the no-arg index keeps its guarantee (no cap regression) ----------
idx = D.tools_report()
check("the no-arg index still lists the core tools",
      {"fs.read", "shell.exec", "grep.search"} <= set(idx.get("tools") or {}),
      len(idx.get("tools") or {}))

print("\n%d/%d checks passed" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
