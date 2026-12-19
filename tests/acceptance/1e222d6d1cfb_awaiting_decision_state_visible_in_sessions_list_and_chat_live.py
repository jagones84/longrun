#!/usr/bin/env python3
"""1e222d6d1cfb: a session parked on human.ask is VISIBLE as awaiting-decision.

Before (live 2026-12-19): a turn ending on `human.ask` closed, /api/chat/live
answered empty, and the sessions list said only "idle" — the session
muse-mcp-marketplace-test sat on an operator grant request that nobody could
see and read as simply stopped/switched off.

Now: `stores.awaiting_decision_of` derives the pending ask from the transcript
tail (the final assistant message carries the flattened HITL payload), the
session summary row carries `awaiting_decision`, and list_sessions serves it.
"""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="longrun-await-")
for key in ("CONFIG_DIR", "DATA_HOME", "DATA_DIR", "SESSIONS_DIR"):
    os.environ["LONGRUN_" + key] = os.path.join(TMP, key)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.memory import stores

HITL_MSG = {"role": "assistant", "content": "⏸ Your decision is needed: grant?",
            "ts": 1797720814.0, "hitl": True, "question": "grant?",
            "options": ["Grant", "Do not grant"], "open": 1, "reason": "hitl"}
USER_MSG = {"role": "user", "content": "granted", "ts": 1797720900.0}
PLAIN_MSG = {"role": "assistant", "content": "Done.", "ts": 1797720950.0}


class AwaitingDecisionOf(unittest.TestCase):
    def test_parked_session_is_derived(self):
        out = stores.awaiting_decision_of([USER_MSG, HITL_MSG])
        self.assertIsNotNone(out)
        self.assertEqual(out["question"], "grant?")
        self.assertEqual(out["options"], ["Grant", "Do not grant"])
        self.assertEqual(out["since"], 1797720814.0)

    def test_answered_ask_is_not_pending(self):
        self.assertIsNone(stores.awaiting_decision_of([HITL_MSG, USER_MSG]))

    def test_plain_close_is_not_pending(self):
        self.assertIsNone(stores.awaiting_decision_of([USER_MSG, PLAIN_MSG]))

    def test_empty_and_user_tail_are_not_pending(self):
        self.assertIsNone(stores.awaiting_decision_of([]))
        self.assertIsNone(stores.awaiting_decision_of([USER_MSG]))

    def test_summary_row_carries_the_field(self):
        sess = {"id": "pin-await", "title": "t", "created": 1.0,
                "messages": [USER_MSG, HITL_MSG]}
        row = stores._session_summary_row(sess)
        self.assertIsNotNone(row["awaiting_decision"])
        self.assertEqual(row["awaiting_decision"]["question"], "grant?")
        sess2 = {"id": "pin-done", "title": "t", "created": 1.0,
                 "messages": [HITL_MSG, USER_MSG, PLAIN_MSG]}
        self.assertIsNone(stores._session_summary_row(sess2)["awaiting_decision"])

    def test_list_sessions_serves_it(self):
        sdir = tempfile.mkdtemp(prefix="longrun-await-sessions-")
        sess = {"id": "pin-parked", "title": "parked", "created": 1.0,
                "updated": 2.0, "messages": [USER_MSG, HITL_MSG]}
        with open(os.path.join(sdir, "pin-parked.json"), "w", encoding="utf-8") as f:
            json.dump(sess, f)
        with patch.object(stores, "SESSIONS_DIR", sdir):
            rows = {r["id"]: r for r in stores.list_sessions()}
        self.assertIn("pin-parked", rows)
        ad = rows["pin-parked"].get("awaiting_decision")
        self.assertIsNotNone(ad, "list_sessions row must expose awaiting_decision")
        self.assertEqual(ad["question"], "grant?")


if __name__ == "__main__":
    unittest.main(verbosity=2)
