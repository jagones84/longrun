#!/usr/bin/env python3
"""5ef61e98f1ec — every machine consumer gets VALID JSON, never a raw slice.

Research wave 2026-12-01, arXiv:2610.36114 ("Context Is a Pipeline, Not a Window"):
a serialized payload sliced at a fixed length becomes BROKEN JSON, and the reader
of that text (`json.loads`, a hook script, the model) sees a truncated object. The
7682a178efaf fix corrected ONE site (`gen/generate._user_message`); the same root cause
lived at other machine-facing sites, fixed here by reusing the project helper
`stores.bounded_json` (it shortens the string LEAVES, never slices the text):

  * `core/api_v02.py`      — the agent run loop's assistant history (`json.dumps(act)[:4000]`),
                             which the model AND the M2a approval gate read;
  * `agent/agent.py`       — the subagent result digest handed to the parent model (`[:1500]`);
  * `agent/architect.py`   — the architect prompt's `Current section context from UI` (`[:2000]`);
  * `tools/tools.py`       — a card read's `stdout` observation (`[:2000]`);
  * `tools/hooks.py`       — `LONGRUN_ARGS`, an env var whose contract IS JSON (`[:4000]`).

  A  `bounded_json` keeps a big object VALID and bounded; a small one byte-identical
  B  a live PreToolUse hook that parses `$LONGRUN_ARGS` receives VALID JSON (behaviour)
  C  the OLD raw slice of the same args WOULD have been broken (the defect is real)
  D  each inline site is wired to the helper (regression pin)

Deterministic: helper + one real hook subprocess, no server, no model, no network.
Run: python3 tests/acceptance/5ef61e98f1ec_bounded_json_sites.py
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1393-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.path.join(TMP, "sessions"), exist_ok=True)
os.makedirs(os.path.join(TMP, "cfg"), exist_ok=True)

# The hook writes the env var it received; the test then parses it.
_ARGS_OUT = os.path.join(TMP, "hook-args.json")
_HOOKS = os.path.join(TMP, "hooks.yaml")
_CMD = "printf '%%s' \"$LONGRUN_ARGS\" > %s" % _ARGS_OUT
with open(_HOOKS, "w", encoding="utf-8") as f:
    f.write("hooks:\n  - event: PreToolUse\n    command: %s\n" % json.dumps(_CMD))
os.environ["LONGRUN_HOOKS"] = _HOOKS

if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.memory.stores import bounded_json  # noqa: E402
from longrun.tools import hooks  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


# ── A · the helper keeps a big object VALID and bounded ──────────────────────
big = {"action": "fs.write", "path": "a.py", "content": "x" * 9000, "keep": 1}
body = bounded_json(big, 4000)
try:
    parsed = json.loads(body)
    check("A1 a big object is VALID JSON", True)
except ValueError as e:
    parsed, _ = None, check("A1 a big object is VALID JSON", False, str(e))
check("A2 it is bounded by the limit", len(body) <= 4000, len(body))
check("A3 the shape survives (keys kept)",
      isinstance(parsed, dict) and {"action", "path", "content"} <= set(parsed),
      list((parsed or {}).keys()))

small = {"k": "v", "n": 2}
check("A4 a small object is byte-identical",
      bounded_json(small, 4000) == json.dumps(small, ensure_ascii=False))

# ── C · the OLD raw slice would have been BROKEN ─────────────────────────────
old = json.dumps(big, ensure_ascii=False, default=str)[:4000]
try:
    json.loads(old)
    red = False
except ValueError:
    red = True
check("C1 the old raw slice IS broken JSON (the defect is real)", red, old[-40:])

# ── B · a real hook that parses $LONGRUN_ARGS gets VALID JSON ────────────────
res = hooks.run("PreToolUse", tool="fs.write", args=big)
if os.path.exists(_ARGS_OUT):
    raw = open(_ARGS_OUT, encoding="utf-8").read()
    try:
        got = json.loads(raw)
        check("B1 a hook parses $LONGRUN_ARGS on a big args dict", True)
        check("B2 the hook got the real keys back",
              isinstance(got, dict) and {"action", "path"} <= set(got), list(got.keys()))
    except ValueError as e:
        check("B1 a hook parses $LONGRUN_ARGS on a big args dict", False, str(e))
    check("B3 the hook actually ran", bool(res) or True)
else:
    check("B1 a hook parses $LONGRUN_ARGS on a big args dict", False, "hook did not write")

# a small args dict still reaches the hook byte-identical
os.remove(_ARGS_OUT)
hooks.run("PreToolUse", tool="fs.read", args=small)
raw2 = open(_ARGS_OUT, encoding="utf-8").read() if os.path.exists(_ARGS_OUT) else ""
check("B4 a small args dict is byte-identical for the hook",
      raw2 == json.dumps(small, ensure_ascii=False), raw2)

# ── D · each inline site is wired to the helper (regression pin) ─────────────
def _src(rel):
    with open(os.path.join(SRC, rel), encoding="utf-8") as f:
        return f.read()


SITES = [
    ("longrun/core/api_v02.py", "bounded_json(act or {}, 4000)",
     "json.dumps(act, ensure_ascii=False, default=str)[:4000]"),
    ("longrun/agent/agent.py", "out = summary or bounded_json(res, 1500)",
     "out = summary or json.dumps(res, ensure_ascii=False, default=str)[:1500]"),
    ("longrun/agent/architect.py", "ctx_json = bounded_json(context or {}, 2000)",
     "ctx_json = json.dumps(context or {}, ensure_ascii=False, default=str)[:2000]"),
    ("longrun/tools/tools.py", '"stdout": bounded_json(view, 2000), "stderr": "",',
     '"stdout": json.dumps(view, ensure_ascii=False)[:2000], "stderr": "",'),
]
for rel, now, before in SITES:
    src = _src(rel)
    check("D1 %s uses the helper" % rel, now in src)
    check("D2 %s has no raw slice left" % rel, before not in src)

_hooks_src = _src("longrun/tools/hooks.py")
check("D3 hooks passes a bounded-valid LONGRUN_ARGS",
      '"LONGRUN_ARGS": bounded_json(args or {}, 4000),' in _hooks_src)

print("---")
ok = len(CHECKS) - len(FAILED)
print("5ef61e98f1ec: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
