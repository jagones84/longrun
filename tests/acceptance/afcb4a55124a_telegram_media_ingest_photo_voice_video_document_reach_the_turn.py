#!/usr/bin/env python3
"""afcb4a55124a — Telegram INBOUND media reaches the turn (photo/voice/video/doc).

Operator, 2026-12-08: "If I send an audio, image, or video from Telegram to you,
you do nothing. See how the media are treated in the webapp and fix the Telegram
case; no duplication of code, just the Telegram adapter."

The defect: `channel._handle_update` read `msg["text"] or msg["caption"]` and
returned on an empty string, so every attachment WITHOUT a caption was dropped in
silence. The fix is confined to the Telegram adapter and duplicates NOTHING:

  * persistence is `api_v02.attach_save` — the SAME owner behind the composer's
    `POST /api/attach` (same sanitiser, same dedupe, same visual verdict);
  * the preamble is the composer's own "The user attached the following ...
    - file: <path>", already parsed by `httpapi` and by `agent._extract_image_paths`;
  * speech goes through `voice.voice_stt`, the function behind /api/voice/stt.

Deterministic, offline: a FAKE Bot API serves bytes from memory, `attach_save`
writes into a temp DATA_DIR, the turn starter is stubbed, ffmpeg+whisper are
replaced (the assertion is the WIRING, not the operator's GPU).

Run: python3 tests/acceptance/afcb4a55124a_telegram_media_ingest_photo_voice_video_document_reach_the_turn.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, cond, extra=""):
    ok = bool(cond)
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(extra)[:200]) if extra else ""))


_TMP = tempfile.mkdtemp(prefix="tgmedia-")
os.environ["LONGRUN_DATA_DIR"] = _TMP
os.environ["LONGRUN_TELEGRAM"] = os.path.join(_TMP, "telegram.json")

from longrun.core.telegram import binding, channel, client  # noqa: E402
import longrun.core.httpapi as _httpapi  # noqa: E402
from longrun.agent import agent as _agent  # noqa: E402

BLOBS = {"PHOTO": b"\xff\xd8\xff\xe0" + b"JPEG" * 4,
         "VOICE": b"OggS" + b"\x00" * 40,
         "VIDEO": b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 8,
         "DOC": b"%PDF-1.4 hello"}


class FakeClient:
    """Answers get_file/download_file; records calls. No network."""

    def __init__(self):
        self.calls = []

    def get_file(self, file_id):
        self.calls.append(("getFile", file_id))
        if file_id not in BLOBS:
            raise client.TelegramError("Bad Request: invalid file_id")
        return {"file_id": file_id, "file_size": len(BLOBS[file_id]),
                "file_path": "files/%s.bin" % file_id.lower()}

    def download_file(self, file_path, timeout=None):
        self.calls.append(("download", file_path))
        return BLOBS[file_path.split("/")[-1].split(".")[0].upper()]

    def send_message(self, chat_id, text, **kw):
        self.calls.append(("sendMessage", text))
        return {"message_id": 1}

    def send_chat_action(self, chat_id, action="typing"):
        return {"ok": True}


channel._client = FakeClient()
_started, _transcribed, _saved = [], [], []


def _fake_start(sid, message, mode="", **kw):
    _started.append((sid, message, mode))
    return {"ok": True, "session": sid, "turn_id": "t1"}


def _fake_transcribe(path):
    _transcribed.append(path)
    return {"text": "accendi le luci del salotto"}


_orig_start = _httpapi.start_session_turn
_orig_store = channel._store_media
_httpapi.start_session_turn = _fake_start
channel._transcribe = _fake_transcribe


def _spy_store(desc):
    res = _orig_store(desc)
    _saved.append((desc["kind"], res))
    return res


channel._store_media = _spy_store

binding.reset()
try:
    _d = binding.load()
    _d["paired"] = [{"chat_id": 77, "user_id": 1, "username": "u", "ts": 0}]
    _d.setdefault("pending", {})
    _d["active_chat"] = 77
    binding.save(_d)
    check("P0 the fixture really pairs chat 77", binding.is_paired(binding.load(), 77))

    def _send(payload, mid=1, caption=""):
        # A REAL turn finalises its `_Live` on `chat.done`; the stubbed starter
        # below never runs that relay, so the single-live-reply slot must be
        # released here or `_pump()` would queue every turn after the first.
        channel._live["obj"] = None
        channel._pending.clear()
        del _started[:], _transcribed[:], _saved[:]
        msg = dict(payload, chat={"id": 77}, from_=None, message_id=mid)
        msg["from"] = {"id": 1, "username": "u"}
        channel._ingest_media(77, msg, caption)
        return list(_started)

    # ---- A: the premise -----------------------------------------------------
    _ph = channel._media_of({"photo": [{"file_id": "small"}, {"file_id": "PHOTO"}]})
    check("A0 a caption-less photo HAS a descriptor (old code saw '')", _ph, _ph)
    check("A1 a text-only message carries NO media", channel._media_of({"text": "x"}) == [])
    check("A2 a photo contributes its LARGEST copy, not the thumbnail",
          _ph and _ph[0]["file_id"] == "PHOTO", _ph)

    # ---- B: a caption-less PHOTO starts a turn ------------------------------
    st = _send({"photo": [{"file_id": "PHOTO"}]})
    check("B1 a caption-less PHOTO starts exactly one turn", len(st) == 1, st)
    _sid, _msg = st[0][0], st[0][1]
    check("B2 the turn runs on the bound session", _sid == binding.SESSION_ID, _sid)
    check("B3 the message carries the composer's OWN preamble",
          "The user attached the following \u2014 read/consider them FIRST:" in _msg, _msg)
    _paths = [ln[8:] for ln in _msg.splitlines() if ln.startswith("- file: ")]
    check("B4 the preamble names the file as `- file: <abs path>`", len(_paths) == 1, _msg)
    check("B5 the stored path EXISTS on disk", _paths and os.path.isfile(_paths[0]), _paths)
    check("B6 the bytes are the ones Telegram served",
          _paths and open(_paths[0], "rb").read() == BLOBS["PHOTO"])

    # ---- C: the vision path really picks it up (no new agent code) ----------
    check("C1 agent._extract_image_paths resolves it (JAG-417 untouched)",
          _paths and _agent._extract_image_paths(_msg) == _paths,
          _agent._extract_image_paths(_msg))

    # ---- D: reuse, not duplication -----------------------------------------
    check("D1 persistence went through attach_save with visual=True",
          _saved and _saved[0][1].get("visual") is True, _saved)
    check("D2 the file landed in DATA_DIR/attachments/<session>/",
          _paths and ("/attachments/%s/" % binding.SESSION_ID) in _paths[0], _paths)

    # ---- E: a VOICE note is transcribed and reaches the turn ----------------
    st = _send({"voice": {"file_id": "VOICE", "mime_type": "audio/ogg", "duration": 3}})
    check("E1 a caption-less VOICE note starts a turn", len(st) == 1, st)
    check("E2 the transcript IS the message",
          st and st[0][1].startswith("accendi le luci del salotto"),
          st[0][1][:120] if st else "")
    check("E3 the audio went through voice_stt exactly once",
          len(_transcribed) == 1, _transcribed)
    check("E4 transcript AND preamble both ride the turn", st and "- file: " in st[0][1])

    # ---- F: caption + media are BOTH kept -----------------------------------
    st = _send({"document": {"file_id": "DOC", "file_name": "report.pdf",
                              "mime_type": "application/pdf"}}, mid=3, caption="leggi questo")
    check("F1 a captioned document keeps the caption",
          st and "leggi questo" in st[0][1], st[0][1][:200] if st else "")
    check("F2 ... and still declares the attachment", st and "- file: " in st[0][1])
    check("F3 the document kept its own NAME", st and "report.pdf" in st[0][1])
    check("F4 a PDF is not transcribed (only speech is)", _transcribed == [], _transcribed)

    # ---- G: a video reaches the turn ---------------------------------------
    st = _send({"video": {"file_id": "VIDEO", "mime_type": "video/mp4", "duration": 9}}, mid=4)
    check("G1 a caption-less VIDEO starts a turn", len(st) == 1, st)
    check("G2 the video is declared as a real file", st and "- file: " in st[0][1])
    check("G3 a video is NOT sent to whisper", _transcribed == [], _transcribed)

    # ---- H: a file the Bot API refuses does not silence the operator --------
    st = _send({"document": {"file_id": "MISSING", "file_name": "x.pdf"}}, mid=5)
    check("H1 an unresolvable file still starts a turn (no silent drop)",
          len(st) == 1, st)
    check("H2 the turn SAYS the attachment could not be read",
          st and "could not be read" in st[0][1], st[0][1][:200] if st else "")

finally:
    _httpapi.start_session_turn = _orig_start
    channel._store_media = _orig_store
    channel._client = None

print()
print("%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
