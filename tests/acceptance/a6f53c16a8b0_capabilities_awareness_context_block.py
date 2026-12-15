#!/usr/bin/env python3
"""a6f53c16a8b0 — capabilities awareness context block

WHY: on 2026-12-15 the operator asked longrun about its Google Calendar
connector and longrun said it did not know what it was: the connector was
installed (disabled, missing its OAuth credentials file) but the agent's
context said nothing about the harness's own installed capabilities.

The fix is a per-turn volatile block (`core/capabilities.context_block`,
appended by `model/prompt.memory_block` next to the operator-memory
block) rendering live state — connectors with installed/enabled/missing
key NAMES, MCP servers, scheduler, vault, devices. Names and states
only: a secret VALUE must never appear in it.

Run: python3 tests/acceptance/a6f53c16a8b0_capabilities_awareness_context_block.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="capabilities-")
os.environ["LONGRUN_DATA_DIR"] = TMP
os.environ["LONGRUN_OPERATOR_MEMORY_FILE"] = os.path.join(
    TMP, "operator_memory.jsonl")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import capabilities  # noqa: E402
from longrun.model import prompt, vault  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


block = capabilities.context_block()
check("context_block returns a non-empty string",
      isinstance(block, str) and len(block) > 0)
check("block names the mail connector and its missing key by name",
      "mail" in block and "IMAP_PASSWORD" in block, block)
check("block names the calendar connector and its missing key by name",
      "calendar" in block and "GOOGLE_OAUTH_CREDENTIALS" in block, block)
check("block carries scheduler, vault and devices sections",
      "Scheduler:" in block and "Secret vault:" in block
      and "Devices tool:" in block, block)
check("block stays within its size cap",
      len(block) <= capabilities.MAX_BLOCK_CHARS + 20, len(block))

# No secret VALUE ever leaks into the block: seed a sentinel in the temp
# vault; its NAME may be counted, its VALUE must not appear.
check("vault available in pin env", vault.available())
SENTINEL = "sentinel-value-7f3a9c51-do-not-leak"
check("sentinel seeded in temp vault", vault.set("E2E_SENTINEL_KEY", SENTINEL))
block2 = capabilities.context_block()
check("vault value never appears in the block", SENTINEL not in block2)

# A down subsystem degrades to one honest line; the block survives.
from longrun.core import connectors as _conn

_orig = _conn.available
_conn.available = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
try:
    block3 = capabilities.context_block()
finally:
    _conn.available = _orig
check("down subsystem renders 'unavailable', block survives",
      "Connectors: unavailable" in block3 and "Scheduler:" in block3, block3)

# The block reaches the per-turn prompt carrier.
mb = prompt.memory_block()
check("memory_block includes the capabilities block",
      "installed capabilities" in mb and "GOOGLE_OAUTH_CREDENTIALS" in mb)

print("--- %d/%d" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
