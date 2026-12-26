#!/usr/bin/env python3
"""4262a35853d4 — chunk_file caps every chunk at chunk_max_chars (J168 P3 follow-up).

WHY: live screenshot 2026-12-26 — codebase index 680 files / 8778 chunks,
only 1376 vectors, error "Embedding incomplete: 0 of 7402 chunks completed —
HTTP 400: Invalid 'input[5]': maximum input length is 8192 tokens".
Root cause: chunk.py chunking is line-only (`_emit_range` windows by
chunk_lines=60; `chunk_python` add() emits whole function/class bodies
uncapped) with NO char/token cap, so long-line/long-function chunks exceed
8192 tokens. vectors.embed_chunks now excludes over-limit rows by name —
but excluded chunks lose vectors forever instead of being split.

CONTRACT pinned here (RED before the fix):
  * config-owned cap `chunk_max_chars` (config/index.yaml + indexcfg
    DEFAULT_CONFIG, same name/unit/default; live-read like other tuning
    keys) — default 12000 chars ≈ 3000-4000 tokens worst-case code, safely
    under the 8192-token embedder limit (text-embedding-3-small).
  * No chunk returned by chunk_file exceeds the cap: Python function/class
    bodies, the <module> head, doc sections and line-window files are all
    split (prefer line boundaries; hard-split a single over-cap line).
  * Sub-chunks keep the parent name with adjusted start/end.

Deterministic, no network. Run: python3 tests/acceptance/4262a35853d4_*.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-chunk-cap-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "DB"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import chunk as C  # noqa: E402
from longrun.memory import indexcfg  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


CAP = 12000
cfg = {"chunk_lines": 60, "overlap_lines": 8, "chunk_max_chars": CAP}

# --- config contract -------------------------------------------------------
check("indexcfg DEFAULT_CONFIG carries chunk_max_chars=12000",
      indexcfg.DEFAULT_CONFIG.get("chunk_max_chars") == CAP,
      repr(indexcfg.DEFAULT_CONFIG.get("chunk_max_chars")))
try:
    import yaml
    with open(os.path.join(REPO, "config", "index.yaml"), encoding="utf-8") as f:
        shipped = yaml.safe_load(f) or {}
except Exception as e:  # noqa: BLE001
    shipped = {}
    print("yaml load failed: %r" % (e,))
check("config/index.yaml carries chunk_max_chars=12000 (same name/unit/default)",
      shipped.get("chunk_max_chars") == CAP, repr(shipped.get("chunk_max_chars")))

# --- case 1: long Python function body --------------------------------------
body_lines = ["    x_%d = %d" % (i, i) for i in range(3000)]  # ~45k chars, one function
py_text = "def big():\n" + "\n".join(body_lines) + "\n    return x_2999\n"
out = C.chunk_file(py_text, "python", "code", cfg)
check("python: chunks returned", bool(out))
check("python: every chunk <= cap", all(len(c["text"]) <= CAP for c in out),
      "max=%d n=%d" % (max((len(c["text"]) for c in out), default=0), len(out)))
check("python: sub-chunks keep the function name",
      all(c["name"] == "big" for c in out), str([c["name"] for c in out][:5]))
check("python: start/end adjusted (first starts at 1, last ends at EOF)",
      bool(out) and out[0]["start"] == 1 and out[-1]["end"] >= 3001,
      str([(c["start"], c["end"]) for c in out[:3]]))

# --- case 2: single over-cap line (non-Python line window) -------------------
long_line = "y = " + ("a" * 50000)
out2 = C.chunk_file(long_line + "\n", "javascript", "code", cfg)
check("long line: chunks returned", bool(out2))
check("long line: every chunk <= cap (hard-split)",
      all(len(c["text"]) <= CAP for c in out2),
      "max=%d n=%d" % (max((len(c["text"]) for c in out2), default=0), len(out2)))
check("long line: no content lost (joined pieces cover the line)",
      "".join(c["text"] for c in out2).replace("\n", "") == long_line.replace("\n", ""),
      "joined=%d orig=%d" % (sum(len(c["text"]) for c in out2), len(long_line)))

# --- case 3: <module> head over cap ------------------------------------------
head = "# " + ("h" * 30000) + "\n"
mod_text = head + "def f():\n    return 1\n"
out3 = C.chunk_file(mod_text, "python", "code", cfg)
check("module head: every chunk <= cap",
      bool(out3) and all(len(c["text"]) <= CAP for c in out3),
      "max=%d n=%d" % (max((len(c["text"]) for c in out3), default=0), len(out3)))

# --- case 4: doc section over cap (through _emit_range) ----------------------
doc = "# Title\n\n" + "\n".join("word%d " % i for i in range(5000)) + "\n"
out4 = C.chunk_file(doc, "markdown", "doc", cfg)
check("doc: every chunk <= cap",
      bool(out4) and all(len(c["text"]) <= CAP for c in out4),
      "max=%d n=%d" % (max((len(c["text"]) for c in out4), default=0), len(out4)))

# --- case 5: small input untouched (no gratuitous splitting) -----------------
small = "def f():\n    return 1\n"
out5 = C.chunk_file(small, "python", "code", cfg)
check("small python: single chunk, unchanged",
      len(out5) == 1 and out5[0]["name"] == "f" and out5[0]["text"] == small.strip(),
      str(out5))

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
