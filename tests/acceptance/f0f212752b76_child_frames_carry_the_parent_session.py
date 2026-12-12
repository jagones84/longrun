#!/usr/bin/env python3
"""f0f212752b76 — a child's frames carry the PARENT session, so the chat can nest them.

MEASURED (2026-12-12, events.db): 114 bridged tool.call frames carried `subagent_id`
and `parent_run_id` but NO `session` — and the WebUI drops any frame whose `session`
is not the open chat's (08-slash-send.js:655). The operator therefore saw NO
subagent work in the thread that launched it, though every frame had been published.

Root cause: `_tagged` (subagent.py) tagged the child id and the parent RUN id, but
never the parent SESSION — the chat path passes the parent's emitter (which adds
`session` itself), while every path that publishes bare (`on_event is None`) produced
session-less frames.

Contract pinned here:
  A when `session` is passed to spawn, EVERY emitted frame carries it (setdefault:
  an explicit session on the frame still wins);
  B no session -> no session key (no invention);
  C the tag is applied BEFORE the publish/on_event branch, so both paths get it;
  D the subagent.start frame carries goal/max_steps/model as before (no regression).

Deterministic and offline: no service, no model, no network.
Run: python3 tests/acceptance/f0f212752b76_child_frames_carry_the_parent_session.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


P = os.path.join(REPO, "src", "longrun", "agent", "subagent.py")
src = open(P, encoding="utf-8").read()

# ---- A/C. the tag exists, before the branch, using setdefault ---------------
i_tag = src.find("def _tagged(kind, **data):")
i_sess = src.find('data.setdefault("session", session)', i_tag)
i_branch = src.find("if on_event is not None:", i_tag)
check("A1 _tagged tags the frame with the parent session",
      i_sess > 0, "setdefault not found")
check("A2 the tag uses setdefault (an explicit session still wins)",
      'data.setdefault("session", session)' in src[i_tag:i_tag + 900])
check("A3 the tag fires BEFORE the publish/on_event branch (both paths get it)",
      0 < i_sess < i_branch, "ordering")

# ---- B. no session -> no invention -----------------------------------------
check("B1 the tag is guarded on a truthy session",
      "if session:" in src[i_tag:i_tag + 600])

# ---- D. the start frame is unchanged ----------------------------------------
check("D1 subagent.start still carries goal/max_steps/model",
      '_tagged("subagent.start", parent=parent_run_id,' in src
      and "goal=goal, max_steps=max_steps, model=model" in src)

# ---- E. runtime proof: a real spawn emits frames WITH the session -----------
import tempfile
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "DB"):
    os.environ.setdefault("LONGRUN_" + _k,
                          os.path.join(tempfile.mkdtemp(prefix="sf-child-"), _k))

from longrun.agent import subagent  # noqa: E402

seen = []


def _collector(kind, **data):
    seen.append((kind, dict(data)))


# A spawn with NO emitter (on_event=None) publishes bare — the exact path that
# produced the session-less frames. We pass a collector instead to capture what
# _tagged would hand publish(); the session tag must already be on the frame.
spawned = subagent.spawn("probe goal", parent_run_id="probe-parent",
                         max_steps=2, session="sess-parent", on_event=_collector)
sid = spawned.get("subagent_id") if isinstance(spawned, dict) else None
check("E1 the spawn produced a child id", bool(sid), spawned)

start = next((d for k, d in seen if k == "subagent.start"), None)
check("E2 the start frame carries the PARENT session",
      isinstance(start, dict) and start.get("session") == "sess-parent", start)
check("E3 the start frame still carries the child id and the parent run",
      isinstance(start, dict) and start.get("subagent_id") == sid
      and start.get("parent_run_id") == "probe-parent", start)

failed = [i for i, ok in enumerate(RESULTS) if not ok]
print("\n%d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
sys.exit(1 if failed else 0)
