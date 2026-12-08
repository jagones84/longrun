#!/usr/bin/env python3
"""19fb9a393fac — a forbidden provider reply carries a redacted body excerpt in its message

WHY: measured 2026-12-08. `diagnostics._RUNTIME_MESSAGES['provider.request_forbidden']`
told the operator "This is not a key problem; check the provider account and model
access" — a GUESS. The provider's own body often says something completely different
(a payload error, or `key rejected`). `_error_body_text()` already READ the body for
401/402/403 and then threw it away, so the operator got a wrong hint and no clue.

This pin holds the fix: the body's `error.message` (or the raw text) reaches the
message as a REDACTED, TRUNCATED excerpt, and an empty body adds nothing at all.

Run: python3 tests/acceptance/19fb9a393fac_a_forbidden_provider_reply_carries_a_redacted_body_excerpt_in_its_message.py
"""
import io
import json
import os
import sys
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
RESULTS = []

FAKE_KEY = "sk-FAKE1234567890abcdefSECRET"
FAKE_URL = "https://internal.example.invalid/v1/secret-path"


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def http_error(status, body_bytes):
    """A fake HTTPError carrying `body_bytes` in its file object."""
    return urllib.error.HTTPError(
        url="https://api.example.invalid/v1/chat/completions",
        code=status, msg="Forbidden", hdrs=None, fp=io.BytesIO(body_bytes))


def main():
    from longrun.core import diagnostics as dg

    # ---- A: a JSON body with a real provider sentence + a secret and a URL -----
    provider_says = ("The `reasoning_content` in the thinking mode must be passed "
                     "back to the API.")
    raw = json.dumps({"error": {"message": provider_says,
                                "key": FAKE_KEY,
                                "doc": FAKE_URL}}).encode()
    issue = dg.classify_model_error(http_error(403, raw), model="deepseek:deepseek-flash")
    blob = json.dumps(issue)

    check("A1 the issue is classified as the forbidden-provider code",
          issue.get("code") == "provider.request_forbidden", issue.get("code"))
    check("A2 the provider's own sentence reaches the message",
          "reasoning_content" in blob, blob[:300])
    check("A3 the advice is NOT lost (the original hint survives)",
          "Settings" in str(issue.get("message") or "")
          or issue.get("action") == "models", issue.get("message"))
    check("A4 the fake KEY never appears in the issue",
          FAKE_KEY not in blob, "leaked key")
    check("A5 the fake URL never appears in the issue",
          FAKE_URL not in blob, "leaked url")

    # ---- B: an EMPTY body adds nothing ------------------------------------
    empty_issue = dg.classify_model_error(http_error(403, b""), model="deepseek:deepseek-flash")
    empty_blob = json.dumps(empty_issue)
    check("B1 an empty body produces no empty excerpt wrapper",
          "(body:" not in empty_blob and "body: " not in empty_blob, empty_blob[:300])
    check("B2 an empty body still yields the normal message",
          bool(empty_issue.get("message")) and empty_issue.get("code") == "provider.request_forbidden",
          empty_issue.get("code"))

    # ---- C: a plain-text (non-JSON) body is excerpted too ------------------
    plain = b"upstream says: model gpt-x is not enabled for this organization"
    plain_issue = dg.classify_model_error(http_error(403, plain), model="openrouter:x")
    plain_blob = json.dumps(plain_issue)
    check("C1 a non-JSON body is excerpted as text",
          "not enabled for this organization" in plain_blob, plain_blob[:300])

    # ---- D: the excerpt is TRUNCATED --------------------------------------
    long_body = json.dumps({"error": {"message": "E" * 900}}).encode()
    long_issue = dg.classify_model_error(http_error(403, long_body), model="p:m")
    long_msg = long_issue.get("message") or ""
    tail = long_msg.split("Provider said:", 1)[-1]
    check("D1 the excerpt is bounded (<= 200 chars)",
          "Provider said:" in long_msg and len(tail.strip()) <= 210, len(tail))

    # ---- E: the same class of defect for 400/422 --------------------------
    bad = json.dumps({"error": {"message": "tools[2].function.name is invalid"}}).encode()
    rej = dg.classify_model_error(http_error(400, bad), model="deepseek:deepseek-flash")
    check("E1 a 400 body excerpt reaches the request_rejected issue",
          rej.get("code") == "provider.request_rejected"
          and "function.name" in json.dumps(rej), rej.get("code"))

    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
