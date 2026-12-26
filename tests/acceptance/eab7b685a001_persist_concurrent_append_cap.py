#!/usr/bin/env python3
"""eab7b685a001 — persist concurrent append cap

WHY: two confirmed persistence defects (integrator-reproduced 2026-12-14).

C-001 CONCURRENT APPEND LOSS: 10 threads calling `append_message` from
equal-base snapshots left 1 message on disk (prefix-adoption requires
`theirs` strictly longer; equal-length divergent lists never merge), and
6 concurrent `persist_inject` writers lost 5 injects the same way. A chat
that fans work out must not silently drop 9 replies.

C-002 512-CAP DISAGREEMENT: a 586-char existing dir probed `working` in
`core/harness_attach.py` (no cap) but the store truncated to [:512],
persisting a nonexistent path while the label said working. The probe must
refuse >512 (dead + reason); the 512 constant lives ONCE in
`harness_attach.MAX_PATH_CHARS`. The session writer is now
`set_session_harness_session` (the harness resume id, capped at 120).

Deterministic: temp dirs, no server, no model, no network. Snapshots are
all taken BEFORE any writer saves, so the pre-fix code fails by construction
(last writer wins), not by timing.

Run: python3 tests/acceptance/eab7b685a001_persist_concurrent_append_cap.py
"""
import os
import sys
import tempfile
import threading

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-persist-cap-")
os.environ["LONGRUN_DATA_DIR"] = TMP
for _k in ("SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR", "CONFIG_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import harness_attach as ha  # noqa: E402
from longrun.memory import stores as S  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def msg(text, role="user"):
    return {"role": role, "content": text, "ts": 1.0}


# ---- C-001a: 10 concurrent appends from equal-base snapshots, none lost ----
SID_A = "cap-concurrent"
S.save_session({"id": SID_A, "title": SID_A, "messages": [msg("base")]})
_snaps_a = [S.load_session(SID_A) for _ in range(10)]
_bar_a = threading.Barrier(10)


def _worker_a(i):
    _bar_a.wait()  # all snapshots are equal-base by construction (taken above)
    S.append_message(_snaps_a[i], "user", "append-%d" % i)


_threads = [threading.Thread(target=_worker_a, args=(i,)) for i in range(10)]
for _t in _threads:
    _t.start()
for _t in _threads:
    _t.join()
_disk_a = S.load_session(SID_A)
_got_a = sorted(m.get("content") for m in (_disk_a.get("messages") or []))
check("A1 concurrent appends: 10 of 10 survive",
      len(_got_a) == 11 and all("append-%d" % i in _got_a for i in range(10)),
      _got_a)

# ---- C-001b: 6 concurrent injects from equal-base snapshots, none lost ------
SID_B = "cap-inject"
S.save_session({"id": SID_B, "title": SID_B, "messages": [msg("base")]})
_snaps_b = [S.load_session(SID_B) for _ in range(6)]
_bar_b = threading.Barrier(6)


def _worker_b(i):
    _bar_b.wait()
    S.persist_inject(_snaps_b[i], "handoff", "inject-%d" % i)


_threads = [threading.Thread(target=_worker_b, args=(i,)) for i in range(6)]
for _t in _threads:
    _t.start()
for _t in _threads:
    _t.join()
_disk_b = S.load_session(SID_B)
_got_b = sorted(r.get("text") for r in (_disk_b.get("injects") or []))
check("B1 concurrent injects: 6 of 6 survive",
      len(_got_b) == 6 and all("inject-%d" % i in _got_b for i in range(6)),
      _got_b)
check("B2 the inject boundary counts the messages really on disk",
      all((r.get("after") or 0) == 1 for r in (_disk_b.get("injects") or [])),
      _disk_b.get("injects"))
check("B3 concurrent injects do not drop the turn's messages",
      [m.get("content") for m in (_disk_b.get("messages") or [])] == ["base"],
      _disk_b.get("messages"))

# ---- C-002: a 586-char existing dir probes dead-with-reason -----------------
# NOTE: one component cannot exceed 255 bytes, so the long path is nested.
_long = TMP
while len(_long) + 1 + 100 < 586:
    _long = os.path.join(_long, "d" * 100)
_long = os.path.join(_long, "d" * (586 - len(_long) - 1))
assert len(_long) == 586, len(_long)
os.makedirs(_long, exist_ok=True)
_probe = ha.probe_harness(_long)
check("C1 a 586-char dir probes dead (over the 512 cap), never working",
      _probe["status"] == "dead", _probe)
check("C2 the probe names the cap as the reason",
      "512" in str(_probe.get("reason") or ""), _probe)
check("C3 the probe cap constant lives once in harness_attach",
      ha.MAX_PATH_CHARS == 512, ha.MAX_PATH_CHARS)
S.get_or_create_session("cap-harness")
_ref = S.set_session_harness_session("cap-harness", _long)
_disk_c = S.load_session("cap-harness")
check("C4 the resume-id writer caps at 120 (stored == loaded)",
      _ref is not None and (_disk_c or {}).get("harness_session") == _ref
      and len(_ref) == 120, (_ref, (_disk_c or {}).get("harness_session")))

# ---- 512 boundary: exactly 512 is kept whole --------------------------------
_exact = TMP
while len(_exact) + 1 + 100 < 512:
    _exact = os.path.join(_exact, "e" * 100)
_exact = os.path.join(_exact, "e" * (512 - len(_exact) - 1))
assert len(_exact) == 512, len(_exact)
_probe_e = ha.probe_harness(_exact)
check("D1 an exactly-512 path is NOT refused for length",
      "512" not in str(_probe_e.get("reason") or ""), _probe_e)
S.get_or_create_session("cap-harness-512")
_exact_sid = "s" * 120
_ref_e = S.set_session_harness_session("cap-harness-512", _exact_sid)
_disk_e = S.load_session("cap-harness-512")
check("D2 an exactly-120 resume id round-trips whole (no truncation)",
      (_disk_e or {}).get("harness_session") == _exact_sid, (_disk_e or {}).get("harness_session"))

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
