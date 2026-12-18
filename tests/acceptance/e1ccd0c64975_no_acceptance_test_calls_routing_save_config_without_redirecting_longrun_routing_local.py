#!/usr/bin/env python3
"""e1ccd0c64975 — no acceptance test may call routing.save_config without redirecting the live file.

autodebug 20261217-2105 (630119551a60): `0774a5415e74_router_failed_model.py` called
`routing.save_config(...)` with NO `LONGRUN_ROUTING_LOCAL`/`LONGRUN_ROUTING_OVERLAY`
env redirect, so the save landed in the CHECKOUT's own gitignored
`config/routing.local.yaml` (76 bytes: roles.subagent pattern glm). That file then
shadows the shipped `config/routing.yaml` for every later test in the SAME checkout,
reddening ~8 pins that have nothing to do with routing — measured 1725/1745 with
FAIL=20, and 8 turned GREEN once the shadow file was removed.

`save_config` writes `_local_path()`, which honours `LONGRUN_ROUTING_LOCAL` (or the
legacy `LONGRUN_ROUTING_OVERLAY`). A test that calls save_config MUST set one of
them to a path inside its own tempdir. This pin is the guard so the trap cannot
come back: any acceptance test that calls routing.save_config without a redirect
fails here — and a test that sets the env to the checkout's own config/routing.local.yaml
is refused too.

Run: python3 tests/acceptance/e1ccd0c64975_....py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ACC = os.path.join(REPO, "tests", "acceptance")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


CALL = re.compile(r"\brouting\.save_config\s*\(")
REDIRECT = re.compile(r"LONGRUN_ROUTING_(?:LOCAL|OVERLAY)")
# the env value must not point back at the checkout's own live file
CHECKOUT_LOCAL = re.compile(r"['\"][^'\"]*config[/\\]routing\.local\.yaml['\"]")

SELF = os.path.basename(__file__)


def _code(text):
    """The file without comment lines — a docstring mentioning the trap is not a call."""
    return "\n".join(ln for ln in text.splitlines()
                     if not ln.lstrip().startswith("#"))


files = sorted(f for f in os.listdir(ACC) if f.endswith(".py"))
violations = []
for fname in files:
    if fname == SELF:
        continue
    path = os.path.join(ACC, fname)
    try:
        text = _code(open(path, encoding="utf-8").read())
    except OSError:
        continue
    if not CALL.search(text):
        continue
    # a redirect env must be SET (an os.environ.get read alone is not enough)
    sets_redirect = bool(re.search(r"os\.environ\[\s*['\"]LONGRUN_ROUTING_(?:LOCAL|OVERLAY)", text))
    points_at_checkout = bool(CHECKOUT_LOCAL.search(text))
    if not sets_redirect or points_at_checkout:
        violations.append("%s (sets=%s, checkout=%s)" % (
            fname, sets_redirect, points_at_checkout))

check("A1 at least one acceptance test calls routing.save_config (the pin is alive)",
      any(CALL.search(_code(open(os.path.join(ACC, f), encoding="utf-8").read()))
          for f in files if f.endswith(".py") and f != SELF))
check("A2 every such test redirects LONGRUN_ROUTING_LOCAL/OVERLAY to its own temp file",
      not violations, violations)

# and the fixed test itself is asserted to carry the redirect
fixed = _code(open(os.path.join(ACC, "0774a5415e74_router_failed_model.py"),
                   encoding="utf-8").read())
check("B1 0774a5415e74 sets LONGRUN_ROUTING_LOCAL",
      "os.environ[\"LONGRUN_ROUTING_LOCAL\"]" in fixed)
check("B2 its redirect lands in TMP, never the checkout",
      "config/routing.local.yaml" not in fixed,
      [ln for ln in fixed.splitlines() if "routing.local" in ln])

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
