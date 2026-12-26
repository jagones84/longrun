#!/usr/bin/env python3
"""7d665744bc05 — successful-repeat + read-loop crossings register in autodebug.

WHY (measured 2026-12-26, subjob J54.1): only FAILED repeats mechanically
wrote an autodebug entry (`_register_failed_repeat_autodebug`, agent.py:809,
called from the failed-signature lane). A SUCCESSFUL repeat past the blocked
cap was forgiven with a visible warning and a durable `repeat.answered`
event (`_repeat_record`, agent.py:2940) but NEVER registered — and the
per-path read loop (`harness/read_loop.py`, called at agent.py:11157) only
injected a note. Registering those crossings was prompt-only duty, and it
was violated: entry 20261226-1224-architect-read-loop-successful-repeat.md
was filed late, only after the operator asked. A duty that depends on the
model remembering is not a duty; the crossing itself must write the entry.

Contract pinned here (2026-12-26 never-kill contract unchanged):
  * a successful-repeat crossing (`_repeat_record`, every lane) creates or
    bumps exactly ONE OPEN autodebug entry, deduped by slug
    (`successful-repeat-<md5(signature)[:8]>`);
  * a read-loop crossing (the note firing in the turn loop) likewise creates
    or bumps exactly ONE OPEN entry (`read-loop-<md5(signature)[:8]>`);
  * registration is fail-open: an unwritable register never raises into a turn;
  * the turn still completes (no repeat guard kills a turn).

Deterministic: scripted model + stubbed gate (pattern of 741a6dd00165),
temp data home, no network.
Run: python3 tests/acceptance/7d665744bc05_*.py
"""
import atexit
import os
import re
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="lr-autodebug-repeat-")
atexit.register(lambda: shutil.rmtree(TMP, ignore_errors=True))
HOME_TMP = os.path.join(TMP, "home")
os.makedirs(HOME_TMP, exist_ok=True)
os.environ["LONGRUN_DATA_HOME"] = HOME_TMP
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR", "RUNS_DIR",
           "WORKSPACES_ROOT", "THREADS_DIR", "DATA_DIR", "COSTS_DIR"):
    _p = os.path.join(TMP, _k.lower())
    os.environ["LONGRUN_" + _k] = _p
    os.makedirs(_p, exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_CHAT_TOOL_STEPS"] = "60"
os.environ["LONGRUN_CHAT_TOOL_ITERS"] = "120"
os.environ["LONGRUN_REPEAT_SUCCESS_CAP"] = "3"
os.environ["LONGRUN_BLOCKED_REPEAT_CAP"] = "2"
os.environ["LONGRUN_REPEAT_PROGRESS_WINDOW"] = "3"
os.environ["LONGRUN_REPEAT_PROBE_PROGRESS"] = "3"
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.tools import registry  # noqa: E402

registry._external_tools = lambda: {}
from longrun.core import server  # noqa: E402
from longrun.agent import agent as AG  # noqa: E402
from longrun.util import paths as PATHS  # noqa: E402

REG = os.path.join(HOME_TMP, "autodebug")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def entries(kind_slug):
    if not os.path.isdir(REG):
        return []
    return [n for n in sorted(os.listdir(REG))
            if kind_slug in n and "--FIXED" not in n and "--OBSOLETE" not in n]


def body_of(name):
    with open(os.path.join(REG, name), encoding="utf-8") as fh:
        return fh.read()


def occurrences(name):
    m = re.search(r"occurrences: (\d+)", body_of(name))
    return int(m.group(1)) if m else -1


# ---- 1. unit: _repeat_record itself registers (all lanes share it) ---------
AG._repeat_record({"id": "sess-unit"}, "agent.list", 5, "single")
hits = entries("successful-repeat-")
check("1a successful crossing creates exactly one OPEN entry", len(hits) == 1, hits)
if hits:
    b = body_of(hits[0])
    check("1b entry is OPEN with the crossing count",
          "status: open" in b and occurrences(hits[0]) == 5, b[:300])
    check("1c entry names tool and lane",
          "agent.list" in b and "single" in b, b[:300])

AG._repeat_record({"id": "sess-unit"}, "agent.list", 7, "single")
hits2 = entries("successful-repeat-")
check("1d second crossing bumps the SAME entry (dedup by slug)",
      len(hits2) == 1 and occurrences(hits2[0]) == 7, hits2)

AG._repeat_record({"id": "sess-unit"}, "fs.read", 4, "readpath",
                   signature="fs.read|readpath|/x/ARCHITECTURE.md")
check("1e a different signature is a different slug (second entry)",
      len(entries("successful-repeat-")) == 2, entries("successful-repeat-"))

# ---- 2. fail-open: an unwritable register never raises ----------------------
_real_home = PATHS.HOME_DIR
_blocker = os.path.join(TMP, "not-a-dir")
with open(_blocker, "w", encoding="utf-8") as fh:
    fh.write("x")
PATHS.HOME_DIR = _blocker
try:
    AG._repeat_record({"id": "sess-unit"}, "agent.list", 9, "single")
    raised = False
except Exception as exc:  # noqa: BLE001
    raised = repr(exc)
finally:
    PATHS.HOME_DIR = _real_home
check("2 registration failure is swallowed (fail-open)", raised is False, raised)

# ---- 3. integration: receipt lane crossing in a real turn -------------------
def _tool(tool, args):
    import json as _j
    return _j.dumps({"action": "tool", "tool": tool, "args": args})


COMMIT = _tool("evolve.commit", {"name": "receipt-x", "summary": "merge to trunk"})
ANSWER = '{"action":"answer","text":"done"}'
CHUNK = "\n".join("line %03d of ARCHITECTURE.md" % i for i in range(40))


def run_turn(sid, script):
    state = {"n": 0}
    executed = []

    def fake_stream(msgs, model, role, on_delta, usage=None, cancel=None, **kw):
        text = script(state["n"])
        state["n"] += 1
        on_delta("answer", text)
        return text, "", model

    def fake_gated(tool, args, **kw):
        executed.append(tool)
        if tool == "evolve.commit":
            body = '{"noop": true, "commit": "abc1234", "next": "evolve.merge"}'
        elif tool == "fs.read":
            body = CHUNK[: int((args or {}).get("max_bytes") or 200)]
        else:
            body = "ok"
        obs = "[%s] exit=0 ok=True backend=stub sandboxed=False\n%s" % (tool, body)
        return {"status": "executed", "observation": obs,
                "result": {"ok": True, "exit_code": 0, "stdout": body,
                           "stderr": "", "backend": "stub"}}

    server.stream_with_fallback = fake_stream
    server.api_v02.gated_call = fake_gated
    server.chat_once({"id": sid, "messages": [], "workspace": ""},
                     "repeat the identical write", model="mock",
                     on_delta=lambda c, t: None,
                     on_event=lambda kind, **d: None)
    return executed


def transcript(sid):
    sess = server.load_session(sid) or {}
    return "\n".join(str(m.get("content") or "") for m in (sess.get("messages") or []))


run_turn("reg-C1", lambda n: COMMIT if n < 8 else ANSWER)
after = entries("successful-repeat-")
check("3a receipt-lane crossing in a real turn registers (one entry)",
      any("evolve.commit" in body_of(n) for n in after), after)
check("3b turn COMPLETES (never-kill contract intact)",
      "done" in transcript("reg-C1"))
n_commit_entries = len([n for n in after
                        if "evolve.commit" in body_of(n)])
run_turn("reg-C2", lambda n: COMMIT if n < 8 else ANSWER)
after2 = entries("successful-repeat-")
n_commit_entries2 = len([n for n in after2
                         if "evolve.commit" in body_of(n)])
check("3c a second session's crossing bumps, never duplicates",
      n_commit_entries2 == n_commit_entries == 1,
      "%d -> %d" % (n_commit_entries, n_commit_entries2))

# ---- 4. integration: read-loop crossing in a real turn ----------------------
def read(mb):
    return _tool("fs.read", {"path": "/x/ARCHITECTURE.md", "max_bytes": mb})


def script_reads(n):
    seq = [read(8000), read(2000), read(500), read(300), read(100), ANSWER]
    return seq[n] if n < len(seq) else ANSWER


run_turn("reg-R1", script_reads)
rl_hits = entries("read-loop-")
check("4a READ LOOP note fired in the turn",
      "READ LOOP" in transcript("reg-R1"))
check("4b read-loop crossing creates exactly one OPEN entry",
      len(rl_hits) == 1, rl_hits)
if rl_hits:
    b = body_of(rl_hits[0])
    check("4c entry is OPEN and names the path",
          "status: open" in b and "/x/ARCHITECTURE.md" in b, b[:300])
    check("4d occurrences carry the read count (>= limit 3)",
          occurrences(rl_hits[0]) >= 3, occurrences(rl_hits[0]))

# ---- 5. source wiring -------------------------------------------------------
src = open(os.path.join(REPO, "src/longrun/agent/agent.py"),
           encoding="utf-8").read()
rec = src[src.index("def _repeat_record"):]
rec = rec[:rec.index("\n\ndef ", 10) if "\n\ndef " in rec[10:] else len(rec)]
check("5a _repeat_record registers mechanically",
      "_register_repeat_autodebug" in rec)
check("5b read-loop caller registers on the note",
      "_read_note" in src and "read-loop" in src)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
