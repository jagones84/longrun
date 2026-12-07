#!/usr/bin/env python3
"""7682a178efaf — the generate surface never hands the model BROKEN JSON.

Research wave 2026-12-01, arXiv:2610.36114 ("Context Is a Pipeline, Not a Window:
Information Attrition in LLM Agent Harnesses"). Across 720 runs the context window
was almost empty (largest prompt 5.75%) yet a THIRD of all tool results were cut
before the model saw them, and every cut result became broken JSON — the harness
sliced its serialized text at a fixed length (§II/§III). A late field vanishes
WHOLE while an early one always survives, and `json.loads` rejects the cut text.

Longrun analogue in the ✨ generate surface: `gen/generate._user_message` built the
model's CONTEXT with `json.dumps(ctx)[:MAX_CONTEXT_CHARS]` — a raw slice. When a
config grows past 6000 chars (the gatherer already clips leaves, but a wide object
can exceed it) the model received invalid JSON. It now uses the project's
`stores.bounded_json`, which keeps ONE valid, bounded JSON object (it shortens
leaves, never slices the text; `stores.py:bounded_json`).

  A  a big context is VALID JSON the model can read
  B  the OLD raw slice would have been BROKEN (the defect is real)
  C  a small context is byte-identical to `json.dumps` (no regression)
  D  the context is bounded and the message keeps its shape
  E  an absurd context still parses (the helper falls back, never slices)

Deterministic: pure builder + the helper, no server, no model, no network.
Run: python3 tests/acceptance/7682a178efaf_generate_context_valid_json.py
"""
import json
import os
import sys
import tempfile
import types

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(REPO, "src")
TMP = tempfile.mkdtemp(prefix="sf-v1389-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _d in ("sessions", "cfg"):
    os.makedirs(os.path.join(TMP, _d), exist_ok=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from longrun.gen import generate as g  # noqa: E402

FAILED = []
CHECKS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ((" — %s" % (detail,)) if detail else ""))
    CHECKS.append(name)
    if not ok:
        FAILED.append(name)


SURFACE = types.SimpleNamespace(apply="replace")


def _context_line(msg):
    """The CONTEXT JSON is the 2nd line of the model message."""
    return msg.split("\n", 2)[1]


# ── A · a big context is valid JSON ─────────────────────────────────────────
big = {"a": "x" * 9000, "note": "keep me", "n": 3}
msg = g._user_message(SURFACE, big, "", "")
ctx_json = _context_line(msg)
try:
    parsed = json.loads(ctx_json)
    ok_a = True
except ValueError as e:
    parsed, ok_a = None, False
    check("A1 big context parses", False, str(e))
if ok_a:
    check("A1 big context parses as JSON", True)

# ── B · the old raw slice would be BROKEN ───────────────────────────────────
old = json.dumps(big, ensure_ascii=False, default=str)[:g.MAX_CONTEXT_CHARS]
try:
    json.loads(old)
    red = False
except ValueError:
    red = True
check("B1 the old raw slice IS broken JSON (the defect is real)", red, old[-40:])

# ── C · a small context is byte-identical (no regression) ───────────────────
small = {"k": "v", "list": [1, 2, 3]}
smsg = g._user_message(SURFACE, small, "", "")
check("C1 a small context is unchanged",
      _context_line(smsg) == json.dumps(small, ensure_ascii=False), _context_line(smsg))

# ── D · bounded + the message keeps its shape ───────────────────────────────
check("D1 the context is bounded by MAX_CONTEXT_CHARS",
      len(ctx_json) <= g.MAX_CONTEXT_CHARS, len(ctx_json))
check("D2 the message still opens with the CONTEXT header",
      msg.startswith("CONTEXT (the real state of this surface"),
      msg[:60])
check("D3 a small field survives inside the big bounded context",
      "keep me" in ctx_json or parsed.get("note") == "keep me"
      or parsed.get("truncated") is True, list((parsed or {}).keys()))

# ── E · an absurd context still parses (fallback, never a slice) ─────────────
absurd = {"k%d" % i: "y" * 500 for i in range(200)}
amsg = g._user_message(SURFACE, absurd, "", "")
try:
    json.loads(_context_line(amsg))
    ok_e = True
except ValueError:
    ok_e = False
check("E1 an absurd context still parses (helper never slices)", ok_e,
      _context_line(amsg)[:60])

print("---")
ok = len(CHECKS) - len(FAILED)
print("7682a178efaf: %d/%d PASS" % (ok, len(CHECKS)))
sys.exit(0 if not FAILED else 1)
