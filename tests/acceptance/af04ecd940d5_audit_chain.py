#!/usr/bin/env python3
"""af04ecd940d5 — the per-session audit ledgers are tamper-EVIDENT (hash-chained).

Source (read in full from the archive):
  S-2026-12-01-…  Shah et al., *Securing and Auditing Long-Horizon LLM Agents:
                  State-Transfer Auditing and Controls in the Agent Harness*,
                  arXiv:2611.23346 (2026-11-17) — an execution harness moves state
                  between working context, session history, persistent memory and
                  the environment, and a transfer can *rewrite state lossily*
                  (context compaction dropping user constraints). The record at
                  each boundary must be a minimal **hash-chained** entry, or a
                  silent rewrite leaves no trace and failure attribution fails.

Gap against live `src/`: the two per-session ledgers
(`<sid>.compactions.jsonl`, `<sid>.reports.jsonl`) were append-only but NOT
tamper-evident — an edit, a reorder or a mid-file delete left no trace
(`stores.append_compaction_audit` / `append_report_audit` wrote a bare bounded
JSON line). What this pins:

  A  a fresh ledger chains: N writes verifies `ok`, `chained == N`
  B  editing a row's content breaks the chain at that row (`reason: "hash"`)
  C  reordering two rows breaks the chain (`reason: "link"`)
  D  deleting a MIDDLE row breaks the chain at the next row (`reason: "link"`)
  E  a legacy (unchained) prefix is reported as such, not as tampering
  F  a legacy row spliced AFTER a chained one is caught (`reason: "order"`)
  G  a bounded (truncated) row still verifies — the digest is over the STORED payload
  H  `audit_ledgers` reports both ledgers and flips `ok` when either is tampered
  I  an unparseable line is named (`reason: "unparseable"`)

Deterministic: temp stores, no model, no network, no server.
Run: python3 tests/acceptance/af04ecd940d5_audit_chain.py
"""
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

TMP = tempfile.mkdtemp(prefix="sf-v1382-")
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


def _raw(row):
    return json.dumps(row, ensure_ascii=False)


# ── A · a fresh ledger chains ───────────────────────────────────────────────
sid = "chainprobe"
p = stores.compaction_audit_path(sid)
for i in range(3):
    assert stores.append_compaction_audit(sid, {"verdict": "ok", "turn": i})
v = stores.verify_chain(p)
check("A1 a fresh ledger verifies ok", v["ok"] is True, json.dumps(v))
check("A2 every row is chained", v["chained"] == 3 and v["records"] == 3, json.dumps(v))
check("A3 no unchained prefix", v["unchained_prefix"] == 0)
_lines_ok = _lines(p)
check("A4 each stored line is a JSON object carrying prev+h",
      all(json.loads(ln).get("h") and "prev" in json.loads(ln) for ln in _lines_ok))

# ── B · editing a row's content breaks the chain ────────────────────────────
sid_b = "chainedit"
pb = stores.compaction_audit_path(sid_b)
for i in range(3):
    stores.append_compaction_audit(sid_b, {"verdict": "ok", "turn": i, "note": "x"})
ls = _lines(pb)
row = json.loads(ls[1])
row["note"] = "TAMPERED"
ls[1] = _raw(row)
_rewrite(pb, ls)
v = stores.verify_chain(pb)
check("B1 an edited row is caught as a hash break",
      v["ok"] is False and v["reason"] == "hash" and v["broken_at"] == 1, json.dumps(v))

# ── C · reordering two rows breaks the chain ────────────────────────────────
sid_c = "chainreorder"
pc = stores.compaction_audit_path(sid_c)
for i in range(3):
    stores.append_compaction_audit(sid_c, {"verdict": "ok", "turn": i})
ls = _lines(pc)
ls[0], ls[1] = ls[1], ls[0]
_rewrite(pc, ls)
v = stores.verify_chain(pc)
check("C1 a reorder is caught as a link break",
      v["ok"] is False and v["reason"] == "link", json.dumps(v))

# ── D · deleting a MIDDLE row breaks the chain ──────────────────────────────
sid_d = "chaindelete"
pd = stores.compaction_audit_path(sid_d)
for i in range(4):
    stores.append_compaction_audit(sid_d, {"verdict": "ok", "turn": i})
ls = _lines(pd)
del ls[1]
_rewrite(pd, ls)
v = stores.verify_chain(pd)
check("D1 a mid-file delete is caught as a link break",
      v["ok"] is False and v["reason"] == "link" and v["broken_at"] == 1, json.dumps(v))

# ── E · a legacy (unchained) prefix is reported, not flagged ────────────────
sid_e = "chainlegacy"
pe = stores.compaction_audit_path(sid_e)
with open(pe, "w", encoding="utf-8") as fh:
    fh.write(_raw({"verdict": "lossy", "legacy": True}) + "\n")
for i in range(2):
    stores.append_compaction_audit(sid_e, {"verdict": "ok", "turn": i})
v = stores.verify_chain(pe)
check("E1 a legacy prefix is ok and named",
      v["ok"] is True and v["unchained_prefix"] == 1 and v["chained"] == 2, json.dumps(v))

# ── F · a legacy row spliced AFTER a chained row is caught ───────────────────
sid_f = "chainsplice"
pf = stores.compaction_audit_path(sid_f)
for i in range(2):
    stores.append_compaction_audit(sid_f, {"verdict": "ok", "turn": i})
ls = _lines(pf)
ls.append(_raw({"verdict": "ok", "legacy": True}))
_rewrite(pf, ls)
v = stores.verify_chain(pf)
check("F1 an unchained row after a chained one is caught as order",
      v["ok"] is False and v["reason"] == "order", json.dumps(v))

# ── G · a bounded (truncated) row still verifies ────────────────────────────
sid_g = "chainbounds"
pg = stores.compaction_audit_path(sid_g)
stores.append_compaction_audit(sid_g, {"verdict": "ok", "blob": "A" * 40000})
stores.append_compaction_audit(sid_g, {"verdict": "ok", "turn": 1})
ls = _lines(pg)
check("G1 the oversized row was bounded (valid JSON, still a line)",
      isinstance(json.loads(ls[0]), dict) and len(ls[0]) < 40000)
v = stores.verify_chain(pg)
check("G2 a bounded row verifies (digest is over the STORED payload)",
      v["ok"] is True and v["chained"] == 2, json.dumps(v))

# ── H · audit_ledgers reports both ledgers ──────────────────────────────────
sid_h = "chainboth"
stores.append_compaction_audit(sid_h, {"verdict": "ok"})
stores.append_report_audit(sid_h, {"verdict": "supported"})
out = stores.audit_ledgers(sid_h)
check("H1 both ledgers are reported and ok",
      out["ok"] is True and out["compactions"]["chained"] == 1
      and out["reports"]["chained"] == 1, json.dumps(out)[:200])
# tamper the report ledger only
pr = stores.report_audit_path(sid_h)
ls = _lines(pr)
row = json.loads(ls[0])
row["verdict"] = "unsupported"
_rewrite(pr, [_raw(row)])
out = stores.audit_ledgers(sid_h)
check("H2 a tampered report ledger flips the aggregate to not-ok",
      out["ok"] is False and out["compactions"]["ok"] is True
      and out["reports"]["ok"] is False, json.dumps(out)[:200])

# ── I · an unparseable line is named ────────────────────────────────────────
sid_i = "chainbad"
pi = stores.compaction_audit_path(sid_i)
stores.append_compaction_audit(sid_i, {"verdict": "ok"})
with open(pi, "a", encoding="utf-8") as fh:
    fh.write("{not json\n")
v = stores.verify_chain(pi)
check("I1 an unparseable line is caught",
      v["ok"] is False and v["reason"] == "unparseable", json.dumps(v))

# ── J · an empty / missing ledger verifies ok ───────────────────────────────
v = stores.verify_chain(os.path.join(TMP, "sessions", "nope.compactions.jsonl"))
check("J1 a missing ledger is ok with no records",
      v["ok"] is True and v["records"] == 0 and v["chained"] == 0, json.dumps(v))

# ── K · a purged-then-recreated ledger starts a FRESH chain ─────────────────
sid_k = "chainpurge"
pk = stores.compaction_audit_path(sid_k)
stores.append_compaction_audit(sid_k, {"verdict": "ok"})
v1 = stores.verify_chain(pk)
stores.purge_session_artifacts(sid_k)          # deletes the ledger + its head memo
stores.append_compaction_audit(sid_k, {"verdict": "ok"})   # a fresh chain
v2 = stores.verify_chain(pk)
check("K1 a purged-then-recreated ledger starts a fresh chain (no stale head)",
      v1["ok"] and v2["ok"] and v2["chained"] == 1 and v2["unchained_prefix"] == 0,
      json.dumps(v2))

print("---")
ok = sum(1 for c in CHECKS if c not in FAILED)
print("%d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
