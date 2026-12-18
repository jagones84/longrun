#!/usr/bin/env python3
"""e4c1f0a7b2d3 — the multipart upload helpers must actually WORK, not just exist.

2026-12-18: the voice-note feature shipped with `_send_upload(self, method, field,
name, path, caption, reply_to, ctype)` — `chat_id` was never a parameter but the body
still wrote `_field("chat_id", chat_id)`. Every Telegram voice note died with
`name 'chat_id' is not defined`, swallowed by the best-effort except, and `send_photo`
was broken the same way. The pin of that experiment was pure string matching on the
source, so it stayed 16/16 green over a dead feature.

This pin drives the REAL `send_voice` / `send_photo` through an injected opener, so it
is the WIRE body that is asserted — a missing or wrong chat_id fails here.

Run: python3 tests/acceptance/e4c1f0a7b2d3_...py
"""
import inspect
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1613-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data", "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_SESSIONS_DIR": "sessions", "LONGRUN_GRAPH_DIR": "graphs",
    "LONGRUN_EDITS_DIR": "edits", "LONGRUN_RUNS_DIR": "runs",
    "LONGRUN_ROLES_DIR": "roles", "LONGRUN_COSTS_DIR": "costs",
    "LONGRUN_THREADS_DIR": "threads",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core.telegram import client  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


class Resp:
    def read(self):
        return json.dumps({"ok": True, "result": {"message_id": 7}}).encode()

    def close(self):
        pass


def probe(method_name, path, **kw):
    """Call one upload method and hand back the URL + raw multipart body."""
    seen = {}

    def opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["body"] = request.data or b""
        return Resp()

    cli = client.BotClient("tok", opener=opener)
    # The house convention (send_photo) is chat_id FIRST, then the file.
    getattr(cli, method_name)(kw.pop("chat_id"), path, **kw)
    return seen


with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as fh:
    fh.write(b"OggS-fake-audio")
    OGG = fh.name
with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fh:
    fh.write(b"\x89PNG-fake-image")
    PNG = fh.name

# --- 1. send_voice: chat_id is in the BODY, the method is sendVoice ---------
try:
    seen = probe("send_voice", OGG, chat_id=407582054)
    err = ""
except Exception as exc:  # noqa: BLE001 — that IS the bug this pin guards
    seen, err = {}, "%s: %s" % (type(exc).__name__, exc)
check("V1 send_voice does not raise", not err, err)
check("V2 it posts to the sendVoice method",
      seen.get("url", "").endswith("/sendVoice"), seen.get("url"))
body = seen.get("body", b"")
check("V3 the chat_id FIELD is in the multipart body",
      b'name="chat_id"' in body and b"407582054" in body,
      body[:200])
check("V4 the file part is named 'voice'", b'name="voice"' in body, body[:200])
check("V5 the clip bytes travel", b"OggS-fake-audio" in body)
check("V6 the part declares audio/ogg", b"audio/ogg" in body)
check("V7 the filename is safe (a quote cannot break the header)",
      b'filename="' in body and b'"\r\n' in body)

# --- 2. send_photo: the SAME refactor broke it too --------------------------
try:
    seen = probe("send_photo", PNG, chat_id=42, caption="ciao")
    err2 = ""
except Exception as exc:  # noqa: BLE001
    seen, err2 = {}, "%s: %s" % (type(exc).__name__, exc)
check("P1 send_photo does not raise", not err2, err2)
check("P2 it still posts to sendPhoto",
      seen.get("url", "").endswith("/sendPhoto"), seen.get("url"))
pbody = seen.get("body", b"")
check("P3 the chat_id field is in the body",
      b'name="chat_id"' in pbody and b"42" in pbody, pbody[:200])
check("P4 the file part is named 'photo'", b'name="photo"' in pbody, pbody[:200])
check("P5 the caption still rides along", b"ciao" in pbody)

# --- 3. positional/keyword contract of the helper ----------------------------
sig = inspect.signature(client.BotClient._send_upload)
check("S1 _send_upload takes chat_id", "chat_id" in sig.parameters, str(sig))
check("S2 and it takes the method + the multipart field name",
      {"method", "field", "name", "path"} <= set(sig.parameters), str(sig))
check("S3 no catch-all kwargs hiding a missing parameter",
      not any(p.kind is inspect.Parameter.VAR_KEYWORD
              for p in sig.parameters.values()), str(sig))

print("\ne4c1f0a7b2d3: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) and RESULTS else 1)
