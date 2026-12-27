#!/usr/bin/env python3
"""04439e6a63e1 — a run drains its OWN typed inbox (steers + handoffs), so a session-less subagent is steerable.

WHY (orchestrator protocol W5, 2026-12-23): a subagent is steerable only by
accident today — `subagent.steer` pushes into the bound SESSION's chat inbox and
refuses when there is no session (the normal case). The run loop (`api_v02`) has
NO steer drain at all. W5 gives every run its OWN inbox address (`run:<id>`,
session or not), drains it at every step boundary for `steer_add`/`steer_redirect`
(a directive for the next step) and `handoff` (a child that finished, an
OBSERVATION — never a user bubble), and a session Stop walks the whole run tree
via `parent_run_id`.

Deterministic and offline: the helpers + `RunState` run against an isolated inbox
dir; the loop/subagent contracts are read as source.

Run: python3 tests/acceptance/04439e6a63e1_a_run_drains_its_own_typed_inbox_for_steers_and_handoffs_so_a_session_less_subagent_is_steerable.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-0443-")
os.environ["LONGRUN_SESSION_INBOX_DIR"] = os.path.join(TMP, "session_inbox")
for _k in ("CONFIG_DIR", "DATA_DIR", "SESSIONS_DIR"):
    os.environ.setdefault("LONGRUN_" + _k, os.path.join(TMP, _k))
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.core import api_v02  # noqa: E402
from longrun.util import session_inbox as _sib  # noqa: E402

# ---- A: a run has its OWN inbox address; a session-less run is steerable ----
st = api_v02.new_run("demo goal", model="m", max_steps=3)
check("A1 a run carries a run-scoped inbox id", st.inbox_id == "run:" + st.id, st.inbox_id)
check("A2 the address needs NO session", not getattr(st, "session", None))

r = api_v02.push_run_steer(st.id, "use the fast path")
check("A3 push_run_steer accepts a steer on a session-less run",
      r.get("ok") is True and r.get("kind") == "steer_add", r)
evs = _sib.events(st.inbox_id)
check("A4 it is stored as a typed, PENDING event on the run's inbox",
      len(evs) == 1 and evs[0].get("kind") == "steer_add"
      and evs[0].get("state") == "pending", evs)

api_v02.push_run_steer(st.id, "no — replace with the slow path", kind="steer_redirect")
check("A5 a steer_redirect is stored as its own kind",
      any(e.get("kind") == "steer_redirect" for e in _sib.events(st.inbox_id)))

# ---- B: the run drains steers + handoffs at a boundary ------------------------
_sib.append(st.inbox_id, "handoff", text="child finished: marker LT-S5",
            sender={"type": "subagent", "id": "sub_1"})
got = api_v02._drain_run_inbox(st)
kinds = [g[0] for g in got]
check("B1 the drain returns steers AND the handoff, FIFO",
      kinds == ["steer_add", "steer_redirect", "handoff"], kinds)
check("B2 the handoff carries its sender id (rendered as an observation)",
      # 2026-12-28: the drain row grew a FOURTH element — the child's structured
      # payload (pin a61eb1fc3227, `0bc5335b`). The sender id stays the 3rd.
      got[-1][:3] == ("handoff", "child finished: marker LT-S5", "sub_1")
      and len(got[-1]) == 4 and isinstance(got[-1][3], dict), got[-1])
check("B3 the drained events are no longer pending",
      _sib.pending(st.inbox_id) == [])

# ---- C: public() exposes the inbox depth -------------------------------------
api_v02.push_run_steer(st.id, "one more")
pub = st.public()
check("C1 the run's public view carries a typed inbox snapshot",
      isinstance(pub.get("inbox"), dict) and pub["inbox"].get("pending") == 1, pub.get("inbox"))

# ---- D: a session Stop walks the RUN TREE ------------------------------------
parent = api_v02.new_run("parent")
parent.session = "sess-tree"
child = api_v02.new_run("child")
child.session = None
child.parent_run_id = parent.id
grand = api_v02.new_run("grandchild")
grand.session = None
grand.parent_run_id = child.id
bystander = api_v02.new_run("bystander")
bystander.session = "sess-other"
aborted = api_v02.abort_all_runs(only_session="sess-tree")
check("D1 a session Stop reaches its runs AND their whole subtree",
      parent.id in aborted and child.id in aborted and grand.id in aborted, aborted)
check("D2 it never touches a run of another session", bystander.id not in aborted, aborted)
for _r in (parent, child, grand, bystander):
    api_v02.RUNS.pop(_r.id, None)

# ---- E: the source contracts -------------------------------------------------
API = _read("src/longrun/core/api_v02.py")
check("E1 the run loop drains the run inbox at a step boundary",
      "for _k, _t, _from, _pay in _drain_run_inbox(st):" in API
      and 'if _k == "handoff":' in API)
check("E2 the control route carries a `steer` action addressing the run inbox",
      'str(action or "") == "steer"' in API and "push_run_steer(rid," in API)

SUB = _read("src/longrun/agent/subagent.py")
check("E3 subagent.steer targets the RUN, no session required",
      "_api.run_steer(rid," in SUB and "no session bound" not in SUB)
check("E4 a finished child hands off to the PARENT run's inbox",
      '"handoff"' in SUB and "run_get(parent_run_id)" in SUB
      and "run_inbox_id(_pst)" in SUB)

# ---- F: A2A is OUT of the protocol by construction (decision) -----------------
ACP = _read("src/longrun/interop/acp.py")
check("F1 a2a/send is ledger-only (never dispatches a live task to control)",
      "submitted" in ACP and "ledger" in ACP.lower())

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
