#!/usr/bin/env python3
"""ce2f3562e632 — a provider 403 key limit keeps its body and is classified as quota exhausted

WHY (measured 2026-12-09, session `telegram`): OpenRouter answered 403
`Key limit exceeded (total limit)`. `server._fail_reason` read the HTTPError body
for the `model.failover` event and CONSUMED it, so `diagnostics.classify_model_error`
saw only `HTTP Error 403: Forbidden`, missed the quota markers and told the
operator "this is not a key problem". The real fix is to top up / raise the key.

Run: python3 tests/acceptance/ce2f3562e632_a_provider_403_key_limit_keeps_its_body_and_is_classified_as_quota_exhausted.py
"""
import io
import json
import os
import shutil
import sys
import tempfile
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
_tmp = tempfile.mkdtemp(prefix="prov-quota-")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


os.environ["LONGRUN_OFFLINE"] = "1"
os.environ["LONGRUN_OPTIMIZER"] = "0"
for _key in ("DATA_DIR", "CONFIG_DIR", "SESSIONS_DIR", "GRAPH_DIR", "EDITS_DIR",
             "RUNS_DIR", "ROLES_DIR", "COSTS_DIR", "THREADS_DIR"):
    _p = os.path.join(_tmp, _key.lower())
    os.makedirs(_p, exist_ok=True)
    os.environ["LONGRUN_" + _key] = _p
os.environ["LONGRUN_DB"] = os.path.join(_tmp, "events.db")

from longrun.core import server, diagnostics, httpapi  # noqa: E402

BODY = b'{"error":{"message":"Key limit exceeded (total limit). Manage it at https://openrouter.ai/keys"}}'
err = urllib.error.HTTPError("https://openrouter.ai/api/v1/chat/completions", 403,
                             "Forbidden", {}, io.BytesIO(BODY))

# The failover label reads the body first (this is what consumed it before).
_label = server._fail_reason(err)
check("A1 the failover label quotes the provider's own words",
      "Key limit exceeded" in _label, _label)
check("A2 the body is preserved on the exception after being read",
      getattr(err, "body", b"") == BODY, getattr(err, "body", b""))
check("A3 the label carries no raw URL",
      "https://openrouter.ai" not in _label, _label)

issue = diagnostics.classify_model_error(err, model="openrouter:z-ai/glm-5.3-flash")
check("B1 a 403 whose body names the key limit is QUOTA, not 'forbidden'",
      issue.get("code") == "provider.quota_exhausted", issue)
check("B2 the message sends the operator to the credit, not to the key",
      "no credit" in issue.get("message", "") or "spending limit" in issue.get("message", ""),
      issue.get("message"))
check("B3 the old lie is gone",
      "not a key problem" not in issue.get("message", ""), issue.get("message"))

# The turn's final error names the model that actually failed (last fallback),
# not the routed target a fallback answered for.
err.failed_model = "openrouter:z-ai/glm-5.3-flash"
out = httpapi._chat_failure_issue(err, "telegram", "deepseek:deepseek-flash")
check("C1 the issue names the provider that refused",
      out.get("model") == "openrouter:z-ai/glm-5.3-flash", out)

shutil.rmtree(_tmp, ignore_errors=True)
print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
