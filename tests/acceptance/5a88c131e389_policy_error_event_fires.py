#!/usr/bin/env python3
"""5a88c131e389 (RED) — a malformed guardrail regex is RECORDED, and the record names the field.

f448eee4680d made a non-compiling tool-policy regex safe (deny/always_ask fail CLOSED,
auto_approve is ignored) and its docstring promised: *"Either way the breakage is
recorded as a `policy.error`"*. It never was. `events.publish` is
`publish(kind, **data)` — the EVENT kind is the positional FIRST argument — but both
call sites also passed `kind=<sub-kind>` as a payload keyword, so every publish
raised `TypeError: publish() got multiple values for argument 'kind'`, which the
surrounding `except Exception: pass` swallowed. The operator was told the breakage
would be recorded; it was silent.

Same edit also fixes the label: it named the field "deny" even when the broken regex
lived in `always_ask`/`auto_approve`, and named only the FIRST bad pattern, so the
operator fixed one rule, re-saved, and met the next.

Contract:
  A) the exact call convention the code uses does NOT raise (regression guard —
     the old `kind=` payload keyword did);
  B) a non-compiling DENY pattern publishes one `policy.error` naming field "deny";
  C) a non-compiling ALWAYS_ASK pattern names field "always_ask";
  D) a non-compiling AUTO_APPROVE pattern names field "auto_approve" and never
     auto-approves;
  E) `_sanitize_policy_regexes` publishes one event PER dropped pattern, each naming
     the real field and the pattern, with `when="write"`;
  F) a VALID pattern publishes nothing (no false alarm).

Deterministic: temp env, `publish` captured, no server, no model, no network.
Run: python3 tests/acceptance/5a88c131e389_policy_error_event_fires.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1428-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import events as _EV  # noqa: E402
from longrun.tools import registry as R  # noqa: E402

results = []
BAD = "(?:^|[\\s'\"]\\.env(unbalanced"      # unbalanced parenthesis
EV = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


def _cap(kind, **kw):
    EV.append((kind, kw))
    return {}


# ---- A: the code's call convention must not raise ---------------------------
# This is what the OLD code did (positional event kind + a payload `kind=` kw) —
# it raised TypeError against the real `publish(kind, **data)`.
_orig = _EV.publish
raise_seen = None
try:
    _EV.publish("policy.error", kind="deny_regex", pattern="x", error="e")
except TypeError as _e:
    raise_seen = str(_e)
check("A1 the OLD payload `kind=` keyword raises against the real publish (documents the bug)",
      raise_seen is not None and "multiple values for argument 'kind'" in raise_seen,
      raise_seen)
# The NEW convention must NOT raise.
_ev_ok = True
try:
    _EV.publish("policy.error", field="deny", when="match", pattern="x", error="e")
except Exception as _e:  # noqa: BLE001
    _ev_ok = False
    print("   real publish raised:", _e)
check("A2 the NEW payload (field/when) does NOT raise against the real publish", _ev_ok)

# Capture publishes for the checks below.
import longrun.core.server as _S  # noqa: E402
_S.publish = _cap

# ---- E: sanitize names EVERY dropped pattern and the real field --------------
# (runs first: `_sanitize_policy_regexes` keeps its old signature, so this is the
# clean numeric RED on the pre-fix tree — the event simply never fired.)
EV.clear()
ov = {"tools": {"shell.exec": {"deny": ["(x", "(y"]}}}
R._sanitize_policy_regexes(ov)
check("E1 an all-bad deny list drops the KEY (unchanged, f448eee4680d)",
      "deny" not in ov["tools"]["shell.exec"], str(ov["tools"]["shell.exec"]))
check("E2 ONE policy.error per dropped pattern (both named, not just the first)",
      len(EV) == 2, EV)
check("E3 every event names field 'deny' and when 'write'",
      bool(EV) and all(d.get("field") == "deny" and d.get("when") == "write" for _k, d in EV), EV)
check("E4 both bad patterns are named",
      {d.get("pattern") for _k, d in EV} == {"(x", "(y"}, EV)

# ---- B: a broken DENY pattern is recorded, named "deny" ----------------------
EV.clear()
hit = R.match_patterns([BAD], "ls -la", field="deny")
check("B1 a broken deny pattern still RESTRICTS (returns the pattern)", hit == BAD, repr(hit))
check("B2 a policy.error IS published for the broken deny pattern",
      len(EV) == 1 and EV[0][0] == "policy.error", EV)
check("B3 it names field 'deny' and carries the pattern + error",
      EV and EV[0][1].get("field") == "deny" and EV[0][1].get("pattern") == BAD
      and EV[0][1].get("error"), EV)

# ---- C: a broken ALWAYS_ASK pattern names the real field ---------------------
EV.clear()
hit = R.match_patterns(["^push$", BAD], "ls", field="always_ask")
check("C1 a broken always_ask pattern restricts and is published naming field 'always_ask'",
      hit == BAD and EV and EV[0][1].get("field") == "always_ask", (hit, EV))

# ---- D: a broken AUTO_APPROVE pattern is ignored and named -------------------
EV.clear()
r = R.match_patterns([BAD], "ls", on_broken="ignore", field="auto_approve")
check("D1 a broken auto_approve pattern is IGNORED (returns None)", r is None, repr(r))
check("D2 its policy.error names field 'auto_approve'",
      EV and EV[0][1].get("field") == "auto_approve", EV)

# ---- F: a VALID pattern publishes nothing ------------------------------------
EV.clear()
r = R.match_patterns([r"\bls\b"], "ls -la", field="deny")
check("F1 a valid deny pattern matches with no event", r == r"\bls\b" and not EV, (r, EV))

_K = (sum(results), len(results))
print("\nv1428: %d/%d" % _K)
sys.exit(0 if _K[0] == _K[1] else 1)
