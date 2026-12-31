#!/usr/bin/env python3
"""61af4e060552 — fs.read never reads an IMAGE as text; it redirects to image.view.

Measured 2026-12-31 (image mandate live proofs): the harness had TWO doors for
"look at an image" — `image.view` (delivers PIXELS through the one
`agent._vision_delivery`), and `fs.read` on an image, which handed back a
docio/OCR TRANSCRIPTION as if it were the file's content. The model preferred
`fs.read`: the right answer from the wrong source, chosen by accident.

Locked here:
  A) `fs.read` on an image (`.png`/`.jpg`) returns NO transcription: `content`
     absent, no docio `engine`, `image`/`recommend_visual` set, and the
     observation carries the ABSOLUTE PATH plus an explicit pointer to
     `image.view`;
  B) docio.extract is NEVER called for an image — the class, not the instance;
  C) the pixels really reach the turn: the rendered observation feeds the ONE
     delivery door (`agent._inject_vision_blocks` -> `agent._vision_delivery`) and
     a vision-capable model gets an `image_url` block; a BLIND model gets the
     honest cannot-see note and no invented pixels;
  D) `.pdf` still goes through docio (documents unchanged);
  E) `.txt` reads are unchanged.

Deterministic: temp data home + temp workspace, no model, no network, no server.
Run: python3 tests/acceptance/61af4e060552_fs_read_on_an_image_file_returns_no_docio_ocr_transcription_and_redirects_to_image_view_since_the_harness_delivers_the_pixels_through_the_one_vision_delivery_subroutine_while_pdf_and_text_reads_stay_unchanged.py
"""
import os
import sys
import tempfile
import zlib
import struct

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="fsread-img-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
for _k in ("data", "sessions", "cfg"):
    os.makedirs(os.path.join(TMP, _k), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import imageprep  # noqa: E402
from longrun.tools import tools as T  # noqa: E402
from longrun.memory import docio  # noqa: E402
from longrun.agent import agent  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _png(w, h):
    """A real, tiny PNG (no re-encode needed: `imageprep` keeps it byte for byte)."""
    raw = bytearray()
    for _ in range(h):
        raw.append(0)
        raw += bytes((10, 20, 30)) * w

    def _chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _chunk(b"IEND", b""))


WS = os.path.join(TMP, "ws")
os.makedirs(WS, exist_ok=True)
PNG = os.path.join(WS, "shot.png")
with open(PNG, "wb") as fh:
    fh.write(_png(24, 18))
JPG = os.path.join(WS, "pic.jpg")
with open(JPG, "wb") as fh:
    fh.write(b"\xff\xd8\xff\xe0" + b"\x00" * 64)      # a JPEG signature
PDF = os.path.join(WS, "doc.pdf")
with open(PDF, "wb") as fh:
    fh.write(b"%PDF-1.4 stub")
TXT = os.path.join(WS, "note.txt")
with open(TXT, "w", encoding="utf-8") as fh:
    fh.write("hello text\n")

check("A0 the fixtures ARE recognised as images (the one usability rule)",
      imageprep.is_image(PNG) and imageprep.is_image(JPG))

# ---- A/B: an image is never transcribed; docio is never consulted ------------
_EXTRACTED = []
_orig_extract, _orig_supported = docio.extract, docio.supported


def _recording_extract(path, max_kb=0):
    _EXTRACTED.append(path)
    return {"text": "FAKE-OCR-BODY", "engine": "fake-ocr", "ok": True,
            "quality": 1.0, "recommend_visual": False}


try:
    docio.extract = _recording_extract
    docio.supported = lambda _p: True        # even if docio claims the image, no OCR
    _res = T.execute("fs.read", {"path": PNG, "workspace": WS})
    check("A1 fs.read of a .png succeeds and carries its absolute path",
          _res.get("ok") is True and _res.get("path") == PNG, _res)
    check("A2 it returns NO transcription (no OCR text presented as the read)",
          not str(_res.get("content") or "").strip()
          and _res.get("engine") in (None, ""), _res)
    check("A3 it is marked as an image read (the visual recommendation)",
          _res.get("image") is True and _res.get("recommend_visual") is True, _res)
    _obs = T.observation(dict(_res, tool="fs.read"))
    check("A4 the observation points at image.view (unambiguous redirect)",
          "image.view" in _obs, _obs)
    check("A5 the observation carries the ABSOLUTE path (the delivery door needs it)",
          ("path: " + PNG) in _obs and PNG in _obs, _obs)
    check("B1 docio.extract is NEVER called for an image (the class, not the case)",
          _EXTRACTED == [], _EXTRACTED)
    _resj = T.execute("fs.read", {"path": JPG, "workspace": WS})
    check("B2 the same holds for a .jpg",
          _resj.get("ok") is True and _resj.get("image") is True
          and not str(_resj.get("content") or "").strip() and _EXTRACTED == [],
          (_resj, _EXTRACTED))

    # ---- C: the pixels really reach the turn ---------------------------------
    _orig_vision = agent.model_supports_vision
    try:
        agent.model_supports_vision = lambda _m: True
        _out = agent._inject_vision_blocks(
            [{"role": "user", "content": "[harness] " + _obs}], "vision:model")
        _blocks = _out[-1].get("content")
        _imgs = [b for b in (_blocks or []) if isinstance(b, dict)
                 and b.get("type") == "image_url"]
        check("C1 a vision-capable model RECEIVES the pixels (image_url block)",
              bool(_imgs) and str(_imgs[0].get("image_url", {}).get("url", "")
                                  ).startswith("data:image/"), _blocks)
        agent.model_supports_vision = lambda _m: False
        _blind = agent._inject_vision_blocks(
            [{"role": "user", "content": "[harness] " + _obs}], "text:only")
        _bc = _blind[-1].get("content")
        check("C2 a BLIND model is told plainly (no invented pixels)",
              isinstance(_bc, str) and "You CANNOT see these images" in _bc, _bc)
    finally:
        agent.model_supports_vision = _orig_vision

    # ---- D: a document is still extracted by docio (perimeter: images only) ---
    _EXTRACTED.clear()
    docio.extract = _recording_extract
    _resp = T.execute("fs.read", {"path": PDF, "workspace": WS})
    check("D1 a .pdf still goes through docio and returns its text",
          _resp.get("ok") is True and _resp.get("content") == "FAKE-OCR-BODY"
          and _EXTRACTED == [PDF], (_resp, _EXTRACTED))
finally:
    docio.extract, docio.supported = _orig_extract, _orig_supported

# ---- E: a text read is unchanged ---------------------------------------------
_rest = T.execute("fs.read", {"path": TXT, "workspace": WS})
check("E1 a .txt read is unchanged",
      _rest.get("ok") is True and "hello text" in str(_rest.get("content") or ""),
      _rest)

# ---- F: the tool DESCRIPTION tells the model the same thing -------------------
from longrun.tools import registry as _R  # noqa: E402
_desc = str(((_R.tool_spec("fs.read") or {}).get("schema") or {}).get("description") or "")
check("F1 the fs.read description names image.view and forbids OCR-as-the-read",
      "image.view" in _desc and "NO transcription" in _desc, _desc[:200])

print("\n61af4e060552: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
