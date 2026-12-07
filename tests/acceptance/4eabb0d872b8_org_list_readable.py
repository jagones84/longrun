#!/usr/bin/env python3
"""4eabb0d872b8 — the org list is readable BY THE MODEL, and a truncated list says so.

Two defects measured on session 777378644e9c ("Studio Director", A158):

  * `agent.list` returned the tree in its `agents` field, but the MODEL only ever
    receives the observation's stdout/content body — so it saw `103 designated
    agent(s)` and NOTHING else, and shelled into `agents.json` to enumerate its team.
    The tree is now IN the stdout (one line per agent) and `of` scopes it to a subtree.
  * `sessions.list` printed the FULL count in its header while showing only `limit`
    rows (30 of 127) — a caller could not tell it was truncated.

Deterministic: temp stores, no server process, no model, no network.
Run: python3 tests/acceptance/4eabb0d872b8_org_list_readable.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1485-")
for key, value in (
        ("LONGRUN_DATA_DIR", TMP),
        ("LONGRUN_AGENTS_FILE", os.path.join(TMP, "agents.json")),
        ("LONGRUN_SESSIONS_DIR", os.path.join(TMP, "sessions")),
        ("LONGRUN_GRAPH_DIR", os.path.join(TMP, "graphs")),
        ("LONGRUN_DB", os.path.join(TMP, "events.db"))):
    os.environ[key] = value
os.makedirs(os.path.join(TMP, "sessions"), exist_ok=True)
os.makedirs(os.path.join(TMP, "graphs"), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.agent import agents as AG              # noqa: E402
from longrun.agent.architect import _agent_list     # noqa: E402
from longrun.core import server                     # noqa: E402
from longrun.tools import tools as TOOLS            # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


reg = AG.REGISTRY
boss = reg.designate("s-boss", name="Boss")["agent"]["id"]
kid1 = reg.designate("s-kid1", name="Kid One", reports_to="s-boss")["agent"]["id"]
kid2 = reg.designate("s-kid2", name="Kid Two", reports_to="s-boss")["agent"]["id"]
grand = reg.designate("s-grand", name="Grand Kid", reports_to="s-kid1")["agent"]["id"]
other = reg.designate("s-other", name="Other Root")["agent"]["id"]

# ── A · the MODEL-VISIBLE stdout carries the tree ──────────────────────────
out = _agent_list({})
s = out.get("stdout") or ""
check("A1 stdout carries a line per agent (pipes + session ids), not just a count",
      "|" in s and "sess=" in s and "mgr=" in s, s[:240])
check("A2 every agent id is on its own stdout line",
      all(x in s for x in (boss, kid1, kid2, grand, other)), s[:300])
check("A3 the count is still reported", out.get("count") == 5, out.get("count"))

# ── B · `of` scopes to ONE subtree (a boss lists its own team) ─────────────
sub = _agent_list({"of": boss})
ss = sub.get("stdout") or ""
check("B1 the subtree holds the boss + its whole descendancy",
      all(x in ss for x in (boss, kid1, kid2, grand)), ss[:300])
check("B2 an unrelated root is NOT in the subtree", other not in ss, ss[:300])
check("B3 the subtree count is 4", sub.get("count") == 4, sub.get("count"))
check("B4 `of` accepts the boss by NAME too",
      _agent_list({"of": "Boss"}).get("count") == 4)
# B5 pins the 2026-12-04 fix: the listing NAMES the root's DIRECT reports, because
# `dispatch` reaches only those while the list shows the whole subtree (an agent
# picked a grandchild and the dispatch was refused one round later).
_reports_line = next((ln for ln in ss.splitlines() if "direct reports of" in ln), "")
check("B5 the listing names the root's DIRECT reports (not the whole subtree)",
      kid1 in _reports_line and kid2 in _reports_line and grand not in _reports_line,
      _reports_line)

# ── C · an unknown `of` fails cleanly ──────────────────────────────────────
bad = _agent_list({"of": "A-nope"})
check("C1 an unknown `of` is refused, not silently ignored",
      bad.get("ok") is False and "unknown agent" in str(bad.get("error")),
      bad.get("error"))

# ── D · a truncated sessions.list SAYS how many it shows ───────────────────
_orig = server.list_sessions
server.list_sessions = lambda: [
    {"id": "s%03d" % i, "title": "t%d" % i, "messages": 0, "model": "m",
     "age": "1m"} for i in range(127)]
try:
    d = TOOLS._sessions({"action": "list"}, "s-boss")
finally:
    server.list_sessions = _orig
ds = d.get("stdout") or ""
check("D1 the header still carries the full count", "127 session(s)" in ds, ds[:160])
check("D2 the truncation is named (showing 30 of 127)",
      "showing 30 of 127" in ds, ds[-200:])

print("\n---")
print("4eabb0d872b8: %d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
