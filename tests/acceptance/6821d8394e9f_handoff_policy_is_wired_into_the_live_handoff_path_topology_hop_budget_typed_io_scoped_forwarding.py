#!/usr/bin/env python3
"""6821d8394e9f — handoff policy is wired into the live handoff path.

WHY (measured 2026-12-26): `orchestrate/handoff_policy.py` shipped the four
deterministic decisions (directed edges, hop budget, typed I/O, scoped
forwarding) but NOTHING in `src/` imported it — only its own unit test did
(`grep -rn "handoff_policy" src/` -> the module + its docstring, no caller). So
`record_handoff` accepted ANY sender->recipient, counted NO hops, validated NO
payload, and forwarded free text: the policy was a paper half.

This pins the WIRING:
  * `handoff_policy.admit` composes the four — each check runs ONLY when its
    policy is declared, so an undeclared policy admits (behaviour unchanged);
  * `jobs.handoff_policy_config` reads `config/jobs.yaml` `jobs.handoff`
    (permissive shipped default);
  * the typed delivery seam `util.inbox._deliver_typed` calls the policy for
    every kind="handoff" (job completion, routine result) — a declared rule can
    refuse the edge or project the payload;
  * `jobs.record_handoff` enforces the hop budget over the subjob's own trail.

RED proof: run against the pre-wiring tree (no admit / handoff_policy_config /
_admit_handoff) — LR_TEST_REPO=<checkout-without-the-fix> python3 <this file>.

Deterministic: pure decisions + an isolated inbox dir, server turn stubbed.

Run: python3 tests/acceptance/6821d8394e9f_handoff_policy_is_wired_into_the_live_handoff_path_topology_hop_budget_typed_io_scoped_forwarding.py
"""
import io
import os
import sys
import tempfile


def _repo(start):
    p = start
    while True:
        if os.path.isdir(os.path.join(p, "src", "longrun")):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            raise SystemExit("repository root not found from %s" % start)
        p = parent


# LR_TEST_REPO lets the SAME pin run against a base checkout to prove RED.
REPO = os.environ.get("LR_TEST_REPO") or _repo(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="lr-handoff-wire-")
os.environ["LONGRUN_SESSION_INBOX_DIR"] = os.path.join(TMP, "session_inbox")
os.environ.setdefault("LONGRUN_DATA_DIR", os.path.join(TMP, "data"))
os.environ["LONGRUN_JOBS_FILE"] = os.path.join(TMP, "jobs.json")
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(rel):
    with io.open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()


from longrun.orchestrate import handoff_policy as hp      # noqa: E402
from longrun.orchestrate import jobs as J                 # noqa: E402
from longrun.core import server as srv                    # noqa: E402
from longrun.util import inbox                            # noqa: E402
from longrun.util import session_inbox as _sib            # noqa: E402

# ---- A: the API exists and the seam is wired ------------------------------------
check("A1 handoff_policy.admit exists", callable(getattr(hp, "admit", None)))
check("A2 jobs.handoff_policy_config exists",
      callable(getattr(J, "handoff_policy_config", None)))
check("A3 inbox._admit_handoff exists",
      callable(getattr(inbox, "_admit_handoff", None)))
_INBOX_SRC = _read("src/longrun/util/inbox.py")
check("A4 the typed seam calls the policy for kind=handoff",
      '== "handoff"' in _INBOX_SRC and "_admit_handoff(" in _INBOX_SRC)
_JOBS_SRC = _read("src/longrun/orchestrate/jobs.py")
check("A5 record_handoff consults the hop budget",
      "budget_ok(" in _JOBS_SRC and "handoff_policy_config(" in _JOBS_SRC)

admit = getattr(hp, "admit", None)

# ---- B: pure admit — undeclared admits, declared enforces -----------------------
if callable(admit):
    r = admit(sender="job", recipient="S1", payload={"job": "J1"}, policy=None)
    check("B1 an undeclared policy admits and forwards the payload",
          r.get("ok") is True and r.get("payload") == {"job": "J1"}, r)

    topo = {"topology": {"job": ["S1"]}}
    check("B2 a declared topology allows its edge and refuses another",
          admit(sender="job", recipient="S1", policy=topo)["ok"] is True
          and admit(sender="job", recipient="S2", policy=topo)["ok"] is False,
          topo)

    cap = {"max_hops": 2}
    check("B3 a declared hop budget refuses at the cap",
          admit(payload={}, trail=[1], policy=cap)["ok"] is True
          and admit(payload={}, trail=[1, 1], policy=cap)["ok"] is False, cap)

    sch = {"schema": {"required": ["job"],
                      "properties": {"status": {"type": "string"}}}}
    check("B4 a declared schema refuses a missing/mistyped payload",
          admit(payload={"job": "J1", "status": "done"}, policy=sch)["ok"] is True
          and admit(payload={"status": "done"}, policy=sch)["ok"] is False
          and admit(payload={"job": "J1", "status": 5}, policy=sch)["ok"] is False,
          sch)

    sc = {"fields": ["job"]}
    r = admit(payload={"job": "J1", "secret": "x"}, policy=sc)
    check("B5 declared fields project the payload down to the verified keys",
          r.get("ok") is True and r.get("payload") == {"job": "J1"}, r)
else:
    for n in ("B1", "B2", "B3", "B4", "B5"):
        check(n, False, "handoff_policy.admit missing")

# ---- C: the live typed-delivery seam honours the policy -------------------------
srv.load_session = lambda sid: {"id": sid, "messages": []}
inbox._busy = lambda sid: True
inbox._recent_turn = lambda sid: False
_real_cfg = getattr(J, "handoff_policy_config", None)

# C1 — shipped (permissive) config: a handoff is delivered exactly as before.
SID_OK = "wire-default"
try:
    if callable(_real_cfg):
        J.handoff_policy_config = _real_cfg
    r = inbox.deliver(SID_OK, "job J1 done", kind="handoff",
                      sender={"type": "job", "id": "J1"}, payload={"job": "J1"})
    evs = _sib.events(SID_OK)
    check("C1 an undeclared policy delivers the handoff unchanged",
          r.get("ok") is True and len(evs) == 1 and evs[0].get("kind") == "handoff",
          (r, evs))
except Exception as e:  # noqa: BLE001
    check("C1 an undeclared policy delivers the handoff unchanged", False, repr(e))

# C2 — a declaring topology refuses the edge: no delivery, no event.
SID_DENY = "wire-deny"
try:
    if callable(getattr(J, "handoff_policy_config", None)):
        J.handoff_policy_config = lambda: {"max_hops": 0,
                                           "topology": {"job": ["someone-else"]},
                                           "schema": {}, "fields": []}
    r = inbox.deliver(SID_DENY, "job J2 done", kind="handoff",
                      sender={"type": "job", "id": "J2"}, payload={"job": "J2"})
    check("C2 a refused edge is NOT delivered and leaves no event",
          r.get("ok") is False and _sib.events(SID_DENY) == [], (r, _sib.events(SID_DENY)))
except Exception as e:  # noqa: BLE001
    check("C2 a refused edge is NOT delivered and leaves no event", False, repr(e))

# C3 — a declared field list projects the stored payload.
SID_SCOPE = "wire-scope"
try:
    if callable(getattr(J, "handoff_policy_config", None)):
        J.handoff_policy_config = lambda: {"max_hops": 0, "topology": {},
                                           "schema": {}, "fields": ["job"]}
    inbox.deliver(SID_SCOPE, "job J3 done", kind="handoff",
                  sender={"type": "job", "id": "J3"},
                  payload={"job": "J3", "secret": "drop-me"})
    evs = _sib.events(SID_SCOPE)
    check("C3 a declared field list projects the stored payload",
          len(evs) == 1 and (evs[0].get("payload") or {}) == {"job": "J3"}, evs)
except Exception as e:  # noqa: BLE001
    check("C3 a declared field list projects the stored payload", False, repr(e))
finally:
    if callable(_real_cfg):
        J.handoff_policy_config = _real_cfg

# ---- D: record_handoff enforces the hop budget over the subjob trail ------------
class _FakeSrv(object):
    def __init__(self):
        self.sessions = {}

    def get_or_create_session(self, sid):
        return self.sessions.setdefault(sid, {"id": sid, "messages": [], "injects": []})

    def persist_inject(self, sess, kind, text):
        rec = {"kind": kind, "text": text}
        sess.setdefault("injects", []).append(rec)
        return rec


rh = getattr(J, "record_handoff", None)
if callable(rh) and callable(_real_cfg):
    fake = _FakeSrv()
    _real_srv = J._srv
    J._srv = lambda: fake
    try:
        created = J.JOBS.create("goal 6821d8394e9f", agents=["A1"])
        jid = (created.get("job") or {}).get("id")
        J.JOBS._update(jid, lambda j: j.setdefault("subjobs", {}).update(
            {"J1.1": {"id": "J1.1", "status": "running", "handoffs": [{"id": "x"}]}}))
        # D1 — cap reached (trail already at 1, cap 1): refuse, no inject.
        J.handoff_policy_config = lambda: {"max_hops": 1, "topology": {},
                                           "schema": {}, "fields": []}
        rec = J.record_handoff(jid, "J1.1", "S9", "bounce", "escalation")
        check("D1 the hop budget refuses a handoff at the cap (no inject)",
              rec is None and fake.sessions.get("S9", {}).get("injects", []) == [],
              (rec, fake.sessions.get("S9")))
        # D2 — no cap declared: the handoff is recorded exactly as before.
        J.handoff_policy_config = _real_cfg
        rec = J.record_handoff(jid, "J1.1", "S9", "hello", "escalation")
        check("D2 with no cap declared the handoff is recorded unchanged",
              isinstance(rec, dict) and rec.get("to") == "S9", repr(rec))
    finally:
        J._srv = _real_srv
        J.handoff_policy_config = _real_cfg
else:
    check("D1 the hop budget refuses a handoff at the cap (no inject)", False, "missing")
    check("D2 with no cap declared the handoff is recorded unchanged", False, "missing")

# ---- E: the four review fixes (trail budget, composite topology, scoped text, refusal reporting) ----
# E1 — the inbox hop budget counts prior handoff events from the same sender.
SID_TRAIL = "wire-trail"
try:
    _sib.append(SID_TRAIL, "handoff", text="prior1", sender={"type": "job", "id": "J9"}, payload={"job": "J9"})
    _sib.append(SID_TRAIL, "handoff", text="prior2", sender={"type": "job", "id": "J9"}, payload={"job": "J9"})
    J.handoff_policy_config = lambda: {"max_hops": 2, "topology": {}, "schema": {}, "fields": []}
    r = inbox.deliver(SID_TRAIL, "job J9 done again", kind="handoff", sender={"type": "job", "id": "J9"}, payload={"job": "J9"})
    check("E1 the inbox hop budget refuses at the cap (trail from prior events)", r.get("ok") is False and len(_sib.events(SID_TRAIL)) == 2, (r, _sib.events(SID_TRAIL)))
except Exception as e:  # noqa: BLE001
    check("E1 the inbox hop budget refuses at the cap (trail from prior events)", False, repr(e))
finally:
    J.handoff_policy_config = _real_cfg

# E2 — composite sender "job:J9" matches a lane keyed by type or by id.
for _label, _topo, _sid in (("type lane", {"job": ["wire-topo-type"]}, "wire-topo-type"), ("id lane", {"id:J9": ["wire-topo-id"]}, "wire-topo-id")):
    try:
        J.handoff_policy_config = lambda _t=_topo: {"max_hops": 0, "topology": _t, "schema": {}, "fields": []}
        r = inbox.deliver(_sid, "job J9 done", kind="handoff", sender={"type": "job", "id": "J9"}, payload={"job": "J9"})
        check("E2 composite sender matches the %s" % _label, r.get("ok") is True and len(_sib.events(_sid)) == 1, (r, _sib.events(_sid)))
    except Exception as e:  # noqa: BLE001
        check("E2 composite sender matches the %s" % _label, False, repr(e))
    finally:
        J.handoff_policy_config = _real_cfg

# E3 — scoped forwarding governs the delivered text when payload["text"] survives.
SID_TEXT = "wire-scoped-text"
try:
    J.handoff_policy_config = lambda: {"max_hops": 0, "topology": {}, "schema": {}, "fields": ["text"]}
    inbox.deliver(SID_TEXT, "original body", kind="handoff", sender={"type": "job", "id": "J3"}, payload={"job": "J3", "secret": "drop-me", "text": "scoped body"})
    evs = _sib.events(SID_TEXT)
    check("E3 the scoped text is stored and the secret dropped", len(evs) == 1 and evs[0].get("text") == "scoped body" and (evs[0].get("payload") or {}) == {"text": "scoped body"}, evs)
except Exception as e:  # noqa: BLE001
    check("E3 the scoped text is stored and the secret dropped", False, repr(e))
finally:
    J.handoff_policy_config = _real_cfg

# E4 — a budget refusal in record_handoff is reported, not silent.
try:
    _reported = []
    _real_report = J._report_jobs
    _real_srv2 = J._srv
    J._report_jobs = lambda ok, err="": _reported.append((ok, err))
    J._srv = lambda: fake
    J.handoff_policy_config = lambda: {"max_hops": 1, "topology": {}, "schema": {}, "fields": []}
    rec = J.record_handoff(jid, "J1.1", "S9", "bounce again", "escalation")
    check("E4 a refused hop budget is reported to the health board", rec is None and any(ok is False and "budget" in err for ok, err in _reported), (rec, _reported))
except Exception as e:  # noqa: BLE001
    check("E4 a refused hop budget is reported to the health board", False, repr(e))
finally:
    J._report_jobs = _real_report
    J._srv = _real_srv2
    J.handoff_policy_config = _real_cfg

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
