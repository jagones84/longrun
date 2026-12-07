#!/usr/bin/env python3
"""HoMe (arXiv:2611.34624, section 3.2): locate where a known correction is lost.

Exercise the real store, keyword fallback, and query-conditioned context build.
Source-session writes and answers are fixtures, not an extraction or model eval.
"""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


OLD = "equipment is in locker 12"
NEW = "equipment is in locker 37"
CONTROL = "inventory label is amber"


def first_missing(stored, selected, wire, answer):
    for stage, present in (("storage", stored), ("retrieval", selected),
                           ("context", NEW in wire), ("answer", NEW in answer)):
        if not present:
            return stage
    return "none"


with tempfile.TemporaryDirectory(prefix="sf-v1341-") as tmp:
    root = Path(tmp)
    with patch.dict(os.environ, {
        "LONGRUN_CONFIG_DIR": str(root / "config"),
        "LONGRUN_DATA_DIR": str(root / "data"),
        "LONGRUN_MEMORY_DIR": str(root / "memory"),
        "LONGRUN_DB": str(root / "events.db"),
    }):
        (root / "memory").mkdir()
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
        from longrun.memory import memory  # noqa: E402
        from longrun.model import context_engine, rerank  # noqa: E402

        results = []
        # No embedding service or cross-encoder. Do not mock the store, lexical
        # search, retrieve(), or build(): those are the boundaries under test.
        with patch.object(memory, "semantic_query", return_value=[]), \
                patch.object(rerank, "cfg", return_value={"enabled": False}):
            for case, expected, answer in (
                ("intact", "none", NEW),
                ("omitted write", "storage", OLD),
                ("query miss", "retrieval", OLD),
                ("long record", "context", OLD),
                ("stale answer", "answer", OLD),
            ):
                workspace = str(root / case)
                memory.store("memory.store", OLD, workspace=workspace, origin="user",
                             session="before-move")
                memory.store("memory.store", CONTROL, workspace=workspace, origin="user",
                             session="before-move")
                if expected != "storage":
                    # The selected ID survives retrieve()'s excerpt cap, while
                    # the correction beyond that cap does not reach build's wire.
                    text = ("equipment update " + "." * 300 + " " + NEW
                            if expected == "context" else NEW)
                    memory.store("memory.store", text, workspace=workspace, origin="user",
                                 session="after-move")
                records = memory.query(kind="memory.store", workspace=workspace)
                correction = next((r for r in records if r.get("session") == "after-move"
                                   and NEW in r["content"]), None)
                query = "inventory" if expected == "retrieval" else "inventory equipment locker"
                messages, stats = context_engine.build("System", [], query, workspace=workspace)
                wire = messages[-1]["content"]
                selected = bool(correction and correction["mid"] in stats["memory_ids"])
                observed = first_missing(bool(correction), selected, wire, answer)
                ok = observed == expected and CONTROL in wire
                results.append(ok)
                print("%s %s: first_missing=%s expected=%s control=%s" %
                      ("PASS" if ok else "FAIL", case, observed, expected, CONTROL in wire))

print("e320b82742e8: %d/%d cases" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
