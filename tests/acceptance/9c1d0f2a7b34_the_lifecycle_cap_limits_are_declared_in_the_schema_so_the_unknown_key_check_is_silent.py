#!/usr/bin/env python3
"""9c1d0f2a7b34 — the two lifecycle-cap limits are DECLARED in the schema.

`config/tools.yaml` declares `limits.optimizer_log_keep` and `limits.attribution_keep`,
and the CODE reads them (`evolve/optimizer.py` `_ctx.limit("optimizer_log_keep")`,
`memory/attribution.py` `_ctx.limit("attribution_keep")`) — but `LIMITS_DEFAULTS` in
`model/context_limits.py` did not list them, so `unknown_keys()` reported them as
UNKNOWN KEYS and `self.diagnostics` warned the operator that the settings are ignored
(a warning that would invite the operator to delete two live knobs).

  A  unknown_keys() reports NO unknown key for the `limits` section
  B  optimizer_log_keep resolves to 2000 (the shipped value)
  C  attribution_keep resolves to 5000 (the shipped value)
  D  a real typo in `limits` is STILL named (the checker is not neutered)
"""
import os, sys, tempfile, yaml
os.environ.setdefault("LONGRUN_DATA_DIR", tempfile.mkdtemp(prefix="sf-limits-schema-"))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
from longrun.model import context_limits as cl  # noqa: E402
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)[:200]) if detail else ""))


unknown = cl.unknown_keys().get("unknown") or []
limits_unknown = [r for r in unknown if r.get("section") == "limits"]
check("A1 no unknown key in limits", not limits_unknown, limits_unknown)
check("B1 optimizer_log_keep resolves to 2000",
      int(cl.limit("optimizer_log_keep")) == 2000, cl.limit("optimizer_log_keep"))
check("C1 attribution_keep resolves to 5000",
      int(cl.limit("attribution_keep")) == 5000, cl.limit("attribution_keep"))
# D: the checker still catches a genuine typo (feed it a fake section map)
fake = {"limits": dict(cl.LIMITS_DEFAULTS, a_genuine_typo_key=1)}
found = cl.unknown_keys(fake).get("unknown") or []
check("D1 a real typo is still named",
      any(r.get("key") == "a_genuine_typo_key" for r in found), found)
print("---")
ok = sum(results)
print("9c1d0f2a7b34: %d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
