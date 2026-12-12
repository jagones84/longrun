#!/usr/bin/env python3
"""fcc6cd81ea77 — a gateway 5xx is NOT an answer: `/restart` must survive it.

Operator's screenshot (2026-12-12 05:02:54): `/restart` was **accepted**, and the very
next row said

    "the service answered, but the page could not read the build identity (502 ) —
     reload this page; the restart itself was accepted."

and the page then needed a MANUAL reload, i.e. the restart was never confirmed.

Why it happened (measured, not guessed):
  * the WebUI is reached through `tailscale serve` (8444 -> 127.0.0.1:8790). While the
    unit is exiting, the upstream socket is gone and the PROXY answers: `HTTP/2 502`
    with an EMPTY body (reproduced against a deliberately dead upstream: `HTTP/2 502`,
    `content-length: 0`);
  * `api()` (`webui/assets/app/08-slash-send.js`) turned that into a plain STRING,
    `{error: "502 "}` — HTTP/2 has no reason phrase, hence the dangling space — with
    **no numeric status**;
  * `restartService._poll` read it as "the service ANSWERED but without its identity",
    the branch written for a token-rotation **401**, and `return`ed: the poll stopped,
    `longrun:service-restarted` never fired, the live feed was never reattached.

Contract locked here:
  A  `api()` carries the NUMERIC status on every non-ok answer (`http_status`) and
     builds an error message with no dangling space when the protocol has none;
  B  `_poll` treats 502/503/504 without an identity as the service being AWAY (keep
     polling), and only an authoritative answer without identity (401/403/...) is
     terminal — with the away branch BEFORE the terminal one, because the reverse
     order IS the bug;
  C  the harness's OWN `/api/build` handler can only answer 200, so a 502 can only come
     from a proxy in front of it (this is WHY the gate is sound, not a guess).

Order assertions read CODE with the `//` comment lines stripped: the prose that
documents this bug necessarily quotes `build identity (502 )`, so a naive
`str.find` on the raw block matches the explanation instead of the branch — which is
exactly how the first draft of this pin passed while measuring nothing.

No model, no network, no server.

Run: python3 tests/acceptance/fcc6cd81ea77_restart_survives_a_proxy_502_while_the_service_is_away.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


SEND = read("webui", "assets", "app", "08-slash-send.js")
RESTART = read("webui", "assets", "app", "14-models-approvals.js")
SRV = read("src", "longrun", "core", "httpapi.py")

results = []


def check(name, cond, extra=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(extra)[:300]) if extra else ""))


def _between(start, end, src):
    i = src.find(start)
    if i < 0:
        return ""
    j = src.find(end, i)
    return src[i:j if j >= 0 else len(src)]


def _code(src):
    """The block with its `//` comment lines removed — order pins must measure the
    BRANCHES, never the prose that explains them."""
    return "\n".join(l for l in src.splitlines() if not l.strip().startswith("//"))


API = _between("async function api(method, path, body, opts) {", "\n/* ---- sessions ----", SEND)
POLL_RAW = _between("const _poll = async () => {", "setTimeout(_poll, 800);\n  };", RESTART)
POLL = _code(POLL_RAW)
BUILD = _between('if path == "/api/build":', 'if path == "/api/changelog":', SRV)

# ---- A: the non-ok answer carries the NUMERIC status ------------------------
check("A1 api() stamps the numeric HTTP status on a non-ok answer",
      "http_status: r.status" in API, API[:200])
check("A2 the stamped status is on BOTH non-ok returns (JSON body / text body)",
      API.count("http_status") >= 3, API.count("http_status"))
check("A3 the message has no dangling space when there is no reason phrase",
      # HTTP/2 sends none, and `r.status + " " + r.statusText` produced "502 ".
      'r.statusText ? " " + r.statusText : ""' in API, API[:400])

# ---- B: _poll tells a gateway 5xx from an authoritative answer --------------
check("B1 _poll reads the status its answer carries",
      POLL and "http_status" in POLL, POLL[:300])
check("B2 a gateway 5xx with no identity means the service is AWAY",
      "else if (_gw) { _down = true; }" in POLL, POLL[:300])
check("B3 the gateway class is exactly 502/503/504",
      "[502, 503, 504]" in POLL, POLL[:300])
check("B4 the gateway case is decided BEFORE the terminal 'unreadable identity' branch",
      # the reversed order is exactly the bug: the poll returned on the normal window.
      POLL.find("else if (_gw)") >= 0
      and POLL.find("build identity (") > POLL.find("else if (_gw)"),
      "gw@%d terminal@%d" % (POLL.find("else if (_gw)"), POLL.find("build identity (")))
check("B5 the away branch falls through: it sets _down and never returns",
      # a `return` on that line is the defect this pin exists for.
      "return" not in POLL.split("else if (_gw) { _down = true; }")[1].split("\n")[0])
check("B6 an authoritative answer without identity stays terminal (token rotation)",
      "if (!_answered)" in POLL
      and "build identity (" in POLL
      and "restart unverified" in RESTART)
check("B7 a process the page never read is never reported as 'the SAME process'",
      # with `_down` set and `b == null` the old line printed `started 01:00`.
      "if (!_down && b != null && _el > 20000)" in POLL, POLL[-400:])

# ---- C: the harness's own /api/build can only answer 200 --------------------
check("C1 the pinned handler exists and sends exactly one answer",
      BUILD and BUILD.count("self._send(") == 1, BUILD[:200])
check("C2 that answer is 200 — a 502 can only be a proxy in front of the harness",
      "self._send(200," in BUILD, BUILD[:200])

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
