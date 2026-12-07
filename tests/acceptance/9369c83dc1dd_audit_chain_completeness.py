#!/usr/bin/env python3
"""9369c83dc1dd — completeness, not just tamper-evidence: a LOST TAIL is named.

Source: arXiv:2611.40782, "No Decision Without a Record: Fail-Closed Evidence
Completeness and Its Cost in an Agent Policy Decision Point". Its headline: *tamper
evidence does not imply completeness — a hash chain that has lost its newest entries
still verifies*. The per-session audit ledgers (`memory/stores.py`) admitted exactly
this limit ("a linear chain cannot see a TAIL truncation").

Contract (fail-closed direction, legacy never failed):
  A) an append writes a HEAD anchor beside the ledger; an intact chain is `complete`;
  B) deleting the NEWEST row(s) is caught as `reason: "truncated"` (was: `ok True`);
  C) replacing the newest row with a freshly-chained one is `reason: "head-mismatch"`;
  D) a mid-file edit/reorder/delete is still caught as hash/link/order;
  E) a legacy ledger with NO anchor is reported `anchor False`, never failed;
  F) an anchor BEHIND the file (lag) is not a loss — never a false positive;
  G) `audit_ledgers` aggregates `complete`; a purge drops the anchor + memo.

Deterministic: temp stores, no model, no network, no server.
Run: python3 tests/acceptance/9369c83dc1dd_audit_chain_completeness.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-v1459-")
for _k in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR",
           "GRAPH_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR", "SUBAGENT_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")

from longrun.memory import stores  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


def _lines(path):
    with open(path, encoding="utf-8") as fh:
        return [ln for ln in fh.read().splitlines() if ln.strip()]


def _rewrite(path, lines):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _forge(row, prev):
    """A row with a VALID link+digest for `prev` (so only the anchor can catch it)."""
    row = dict(row)
    row.pop("h", None)          # verify hashes the row WITHOUT `h` — mirror it
    row["prev"] = prev
    payload = stores.bounded_json(row)
    h = stores._row_hash(prev, payload)
    if payload.endswith("}"):
        return payload[:-1] + ("," if len(payload) > 2 else "") + '"h":"%s"}' % h
    return json.dumps({"prev": prev, "h": h})


def _append3(sid):
    for i in range(3):
        stores.append_compaction_audit(sid, {"verdict": "ok", "turn": i})
    return stores.compaction_audit_path(sid)


# ── A · an append writes the anchor; an intact chain is complete ────────────
pa = _append3("compl-a")
check("A1 the HEAD anchor exists beside the ledger",
      os.path.isfile(stores._audit_head_path(pa)), stores._audit_head_path(pa))
va = stores.verify_chain(pa)
check("A2 an intact chain is ok + complete + anchor present",
      va["ok"] is True and va["complete"] is True and va["anchor"] is True
      and va["chained"] == 3, json.dumps(va))
_anc = json.loads(open(stores._audit_head_path(pa), encoding="utf-8").read())
check("A3 the anchor records the count and the head",
      _anc.get("count") == 3 and _anc.get("head") == json.loads(_lines(pa)[-1])["h"],
      json.dumps(_anc))

# ── B · a LOST TAIL (the newest rows deleted) is now caught ─────────────────
pb = _append3("compl-trunc")
ls = _lines(pb)
del ls[-1]                                    # drop the newest row
_rewrite(pb, ls)
vb = stores.verify_chain(pb)
check("B1 a deleted newest row is `truncated` (was the silent-tamper hole)",
      vb["ok"] is False and vb["reason"] == "truncated" and vb["complete"] is False,
      json.dumps(vb))

pb2 = _append3("compl-trunc2")
ls = _lines(pb2)
del ls[-2:]                                   # drop the two newest rows
_rewrite(pb2, ls)
vb2 = stores.verify_chain(pb2)
check("B2 a two-row tail loss is `truncated` too",
      vb2["ok"] is False and vb2["reason"] == "truncated", json.dumps(vb2))

# ── C · the newest row REPLACED by a freshly-chained one ────────────────────
pc = _append3("compl-replace")
ls = _lines(pc)
prev1 = str(json.loads(ls[1])["h"])
forged = json.loads(ls[2])
forged["turn"] = 999                          # a different payload, re-chained
ls[2] = _forge(forged, prev1)
_rewrite(pc, ls)
vc = stores.verify_chain(pc)
check("C1 a re-chained newest row is `head-mismatch`",
      vc["ok"] is False and vc["reason"] == "head-mismatch", json.dumps(vc))

# ── D · the classic breaks are unchanged ────────────────────────────────────
pd = _append3("compl-mid")
ls = _lines(pd)
del ls[1]                                     # mid-file delete
_rewrite(pd, ls)
vd = stores.verify_chain(pd)
check("D1 a mid-file delete is still a `link` break",
      vd["ok"] is False and vd["reason"] == "link", json.dumps(vd))

pe = _append3("compl-edit")
ls = _lines(pe)
row = json.loads(ls[1])
row["turn"] = "TAMPERED"
ls[1] = json.dumps(row, ensure_ascii=False)
_rewrite(pe, ls)
ve = stores.verify_chain(pe)
check("D2 an edited row is still a `hash` break",
      ve["ok"] is False and ve["reason"] == "hash", json.dumps(ve))

# ── E · a legacy ledger with NO anchor: reported, never failed ──────────────
pf = stores.compaction_audit_path("compl-legacy")
with open(pf, "w", encoding="utf-8") as fh:
    fh.write(json.dumps({"verdict": "lossy", "legacy": True}) + "\n")
vf = stores.verify_chain(pf)
check("E1 a legacy ledger is ok with anchor False / complete None",
      vf["ok"] is True and vf["anchor"] is False and vf["complete"] is None,
      json.dumps(vf))

# ── F · an anchor BEHIND the file (lag) is not a loss ───────────────────────
pg = _append3("compl-lag")
_anc_g = json.loads(open(stores._audit_head_path(pg), encoding="utf-8").read())
_anc_g["count"] = 2                           # simulate a lagging anchor (write failed)
with open(stores._audit_head_path(pg), "w", encoding="utf-8") as fh:
    fh.write(json.dumps(_anc_g))
vg = stores.verify_chain(pg)
check("F1 an anchor behind the file is NOT a false `truncated`",
      vg["ok"] is True and vg["complete"] is True, json.dumps(vg))

# ── G · the aggregate + the purge ───────────────────────────────────────────
sid_g = "compl-both"
stores.append_compaction_audit(sid_g, {"verdict": "ok"})
stores.append_report_audit(sid_g, {"verdict": "supported"})
outg = stores.audit_ledgers(sid_g)
check("G1 audit_ledgers aggregates complete=True when both ledgers are intact",
      outg["ok"] is True and outg["complete"] is True, json.dumps(outg)[:200])
pr = stores.report_audit_path(sid_g)
ls = _lines(pr)
del ls[-1]                                    # lose the report ledger's tail
_rewrite(pr, ls)
outg2 = stores.audit_ledgers(sid_g)
check("G2 a lost tail on ONE ledger flips the aggregate",
      outg2["ok"] is False and outg2["complete"] is False
      and outg2["reports"]["reason"] == "truncated", json.dumps(outg2)[:240])

sid_p = "compl-purge"
pp = stores.compaction_audit_path(sid_p)
stores.append_compaction_audit(sid_p, {"verdict": "ok"})
stores.purge_session_artifacts(sid_p)        # sweeps the ledger AND its anchor
check("G3 the purge removed the anchor too",
      not os.path.isfile(stores._audit_head_path(pp)), stores._audit_head_path(pp))
stores.append_compaction_audit(sid_p, {"verdict": "ok"})   # a fresh chain
vp2 = stores.verify_chain(pp)
check("G4 a recreated ledger is complete against its OWN anchor",
      vp2["ok"] is True and vp2["complete"] is True and vp2["chained"] == 1,
      json.dumps(vp2))

# ── S · source locks ────────────────────────────────────────────────────────
_src = open(os.path.join(SRC, "longrun", "memory", "stores.py"), encoding="utf-8").read()
check("S1 the completeness anchor path helper exists",
      "def _audit_head_path(" in _src and "def _read_anchor(" in _src)
check("S2 a lost tail is named `truncated`",
      '"truncated"' in _src and "a LOST TAIL" in _src)
check("S3 the purge drops the count memo + sweeps the anchor",
      "_AUDIT_COUNT.pop(_lp, None)" in _src and "_audit_head_path(_lp)" in _src)

print("---")
ok = sum(1 for c in CHECKS if c not in FAILED)
print("%d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
