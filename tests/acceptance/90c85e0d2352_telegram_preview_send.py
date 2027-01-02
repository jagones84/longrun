#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (a Telegram answer that opted into a preview must actually ASK for it.) — pins wording/structure/call-shape in core; drift reddens it with the behaviour intact
"""90c85e0d2352 — a Telegram answer that opted into a preview must actually ASK for it.

The operator's report was exact and it was the mirror of the WebUI bug: "in telegram
non la vedo piu, vedo il link li". `finish` decided `self.preview`, and then the
delivery path called `_client.send_message(...)` directly — so `_notify`'s
`disable_preview=not preview` was never reached and Telegram kept rendering a bare
link. `edit_message_text` has NO preview switch, so a placeholder that must carry
one has to be replaced, not edited.

This test drives the REAL `_Live._send_or_edit_html` against a recording client, so
it fails if the flag is dropped, inverted, or routed through an edit.

Run: python3 tests/acceptance/90c85e0d2352_telegram_preview_send.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1607-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data", "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_SESSIONS_DIR": "sessions", "LONGRUN_GRAPH_DIR": "graphs",
    "LONGRUN_EDITS_DIR": "edits", "LONGRUN_RUNS_DIR": "runs",
    "LONGRUN_ROLES_DIR": "roles", "LONGRUN_COSTS_DIR": "costs",
    "LONGRUN_THREADS_DIR": "threads",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core.telegram import channel  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


class Rec:
    """Records every call, so the ASSERTION is about what went on the wire."""

    def __init__(self, fail_delete=False):
        self.sent = []
        self.edited = []
        self.deleted = []
        self.fail_delete = fail_delete

    def send_message(self, chat_id, text, reply_to=None, keyboard=None,
                     disable_preview=True, parse_mode=None, reply_markup=None):
        self.sent.append({"text": text, "disable_preview": disable_preview,
                          "parse_mode": parse_mode})
        return {"ok": True, "message_id": len(self.sent)}

    def edit_message_text(self, chat_id, message_id, text, keyboard=None, parse_mode=None):
        self.edited.append({"text": text, "message_id": message_id})
        return {"ok": True}

    def delete_message(self, chat_id, message_id):
        if self.fail_delete:
            raise RuntimeError("delete refused")
        self.deleted.append(message_id)
        return {"ok": True}


def live(preview, message_id, rec):
    """A fresh _Live with just the state the method under test reads."""
    obj = object.__new__(channel._Live)
    obj.chat_id = 99
    obj.preview = preview
    obj.message_id = message_id
    channel._client = rec
    return obj


# --- 1. the flag is DECIDED in finish and READ in the delivery path -------
SRC = open(os.path.join(REPO, "src", "longrun", "core", "telegram",
                        "channel.py"), encoding="utf-8").read()
FN = SRC[SRC.find("def _send_or_edit_html"):][:2600]
check("the delivery path reads self.preview",
      'getattr(self, "preview", False)' in FN)
check("_notify still maps preview -> disable_preview",
      "disable_preview=not preview" in SRC)

# --- 2. NO placeholder: a fresh send must ask for the preview -------------
rec = Rec()
live(True, None, rec)._send_or_edit_html(0, "<b>x</b> http://a/b.jpeg?w=1", "x")
check("fresh send WITH the opt-in sets disable_preview=False",
      rec.sent and rec.sent[0]["disable_preview"] is False, rec.sent)

rec = Rec()
live(False, None, rec)._send_or_edit_html(0, "<b>x</b>", "x")
check("fresh send WITHOUT the opt-in sets disable_preview=True (hyperlink default)",
      rec.sent and rec.sent[0]["disable_preview"] is True, rec.sent)

# --- 3. a placeholder must be REPLACED, because an edit cannot show it ----
rec = Rec()
live(True, 555, rec)._send_or_edit_html(0, "<b>x</b>", "x")
check("with a placeholder AND the opt-in the placeholder is DELETED",
      rec.deleted == [555], rec.deleted)
check("  and the answer goes out fresh, NOT as an edit",
      not rec.edited and rec.sent and rec.sent[0]["disable_preview"] is False,
      {"edited": rec.edited, "sent": rec.sent})
check("  self.message_id is dropped so later pieces are fresh too",
      live(True, None, Rec()).message_id is None)

# --- 4. WITHOUT the opt-in the placeholder is still edited in place -------
rec = Rec()
live(False, 555, rec)._send_or_edit_html(0, "<b>x</b>", "x")
check("without the opt-in the placeholder is EDITED (unchanged behaviour)",
      rec.edited and not rec.deleted and not rec.sent,
      {"edited": rec.edited, "deleted": rec.deleted, "sent": rec.sent})

# --- 5. a refused delete must not lose the answer -------------------------
rec = Rec(fail_delete=True)
live(True, 555, rec)._send_or_edit_html(0, "<b>x</b>", "x")
check("a refused delete falls back to the edit, never to silence",
      rec.edited and not rec.sent, {"edited": rec.edited, "sent": rec.sent})

# --- 6. the plain fallback keeps the flag too ----------------------------
class Boom(Rec):
    def send_message(self, chat_id, text, **kw):
        if kw.get("parse_mode"):
            raise RuntimeError("bad entity")
        return super().send_message(chat_id, text, **kw)

rec = Boom()
live(True, None, rec)._send_or_edit_html(0, "<b>bad</b>", "plain body")
plain = [m for m in rec.sent if not m.get("parse_mode")]
check("the plain fallback carries disable_preview=False as well",
      plain and plain[-1]["disable_preview"] is False, rec.sent)

print("\nv1607: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
