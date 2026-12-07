#!/usr/bin/env python3
"""f55cc5cdb45d (RED) — a hook whose matcher does not compile is named, not silently inert.

`hooks._match` returns `False` when a matcher regex fails to compile
(`except re.error`). A `PreToolUse` hook is a deterministic BLOCK rule (exit 2),
so a typo'd matcher made the rule a silent no-op — the operator believed the guard
was active and no event said otherwise. This is the hook layer's `policy.error`
(f448eee4680d/903880d4ab55): the broken matcher is published as `hook.error` and the inert hook
is dropped at load.

Contract:
  A) a valid matcher loads unchanged;
  B) a malformed matcher is DROPPED and a `hook.error` is published;
  C) a hook with no matcher still loads (matches all — regression);
  D) `_match` stays defensive (a malformed matcher matches nothing).

Deterministic: temp YAML, `_fire` captured, no server, no model.
Run: python3 tests/acceptance/f55cc5cdb45d_hook_matcher_error.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))
os.environ.setdefault("LONGRUN_DATA_DIR", tempfile.mkdtemp(prefix="sf-v1380-"))

from longrun.tools import hooks as H  # noqa: E402

results = []
FIRED = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


# Capture the published events (the module's only side effect we care about).
H._fire = lambda kind, **d: FIRED.append((kind, d))

TMP = tempfile.mkdtemp(prefix="sf-v1380-")


def write(name, body):
    p = os.path.join(TMP, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(body)
    return p


# ---- A: a valid matcher loads (and a matcher-less hook too) --------------------
GOOD = write("good.yaml", (
    "hooks:\n"
    "  - event: PreToolUse\n"
    "    matcher: 'fs\\.(write|edit)'\n"
    "    command: 'true'\n"
    "  - event: PostToolUse\n"
    "    command: 'echo hi'\n"))
out = H._read_hooks(GOOD)
check("A1 a valid matcher loads", len(out) == 2 and out[0]["matcher"] == "fs\\.(write|edit)", out)
check("A2 a hook with no matcher loads (matches all)", out[1]["matcher"] == "", out[1])

# ---- B: a malformed matcher is dropped AND named -------------------------------
FIRED.clear()
BAD = write("bad.yaml", (
    "hooks:\n"
    "  - event: PreToolUse\n"
    "    matcher: 'fs.write('\n"
    "    command: 'true'\n"
    "  - event: PreToolUse\n"
    "    matcher: 'shell.exec'\n"
    "    command: 'true'\n"))
out = H._read_hooks(BAD)
check("B1 the inert hook is dropped, the valid one stays",
      len(out) == 1 and out[0]["matcher"] == "shell.exec", out)
check("B2 a hook.error is published for the broken matcher",
      any(k == "hook.error" and "fs.write(" in str(d.get("matcher")) for k, d in FIRED),
      FIRED)
check("B3 the hook.error names the compile failure",
      any("error" in d for _k, d in FIRED if _k == "hook.error"), FIRED)

# ---- D: _match stays defensive ------------------------------------------------
check("D1 a malformed matcher matches nothing (unchanged)",
      H._match({"matcher": "fs.write("}, "fs.write") is False)
check("D2 an empty matcher matches everything",
      H._match({"matcher": ""}, "anything") is True)
check("D3 a valid matcher matches its tool",
      H._match({"matcher": r"fs\.write"}, "fs.write") is True
      and H._match({"matcher": r"fs\.write"}, "shell.exec") is False)

print("TOTAL %d/%d" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
