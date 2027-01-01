#!/usr/bin/env python3
"""20261231 — an image READ from disk reaches a vision model as pixels.

Operator report (2026-12-31): a vision-capable model could see chat
attachments but not a file it opened itself — `fs.read` returned only OCR
text, so the model needed an external VLM to "see" its own workspace.

The fix reuses the attachment owner, it does not duplicate it:
  A) `_extract_image_paths` also recognizes the `path: <abs>` line that a
     tool observation carries (tools.observation renders the result path).
  B) `_inject_vision_blocks` on such an observation text yields image_url
     blocks for a vision model and an explicit cannot-see note otherwise.
  C) `fs.read` on a photo with no OCR text succeeds (ok=True, path carried)
     instead of failing before the pixels can be delivered; a non-image
     binary with no text still fails honestly.
  D) re-entry is idempotent: a text already carrying a vision note is not
     re-captioned or double-noted (mid-turn conversion runs every call).

Deterministic: no model, server, network or browser.
"""
import base64
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

tmp = tempfile.mkdtemp(prefix="imgfile-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(tmp, "data")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(tmp, "sessions")
os.environ["LONGRUN_DB"] = os.path.join(tmp, "events.db")
os.environ["LONGRUN_CODEBASE_DIR"] = os.path.join(tmp, "codebase")
os.environ["LONGRUN_KNOWLEDGE_DIR"] = os.path.join(tmp, "knowledge")
os.environ["LONGRUN_EMBEDDING_DIR"] = os.path.join(tmp, "embedding")
os.environ["LONGRUN_COSTS_DIR"] = os.path.join(tmp, "costs")
for d in ("data", "cfg", "sessions", "codebase", "knowledge", "embedding", "costs"):
    os.makedirs(os.path.join(tmp, d), exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (("  :: " + str(detail)) if detail and not ok else ""))


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
_img = os.path.join(tmp, "photo.png")
with open(_img, "wb") as f:
    f.write(PNG)

from longrun.agent import agent  # noqa: E402

# ------------------------------------------------ A: path: line extraction --
_obs_text = ("[fs.read] exit=0 ok=True backend=host sandboxed=False\n"
             "content: \n"
             "path: %s\n"
             "result: {\"engine\": \"no text\"}\n\n"
             "Continue: call the next tool, or report the result." % _img)
check("A1 extractor recognizes the observation `path:` line",
      agent._extract_image_paths(_obs_text) == [_img],
      agent._extract_image_paths(_obs_text))
_txt_path = os.path.join(tmp, "notes.txt")
with open(_txt_path, "w", encoding="utf-8") as _f:
    _f.write("hello\n")
check("A2 an EXISTING text file on a `path:` line is NOT an image candidate",
      agent._extract_image_paths("[fs.read] x\npath: %s\n" % _txt_path) == [])
# 2027-01-01 (JAG-461, same commit as this pin): the extractor contract was
# deliberately WIDENED — a path counts WHEREVER it sits (bare on its own line,
# after `- file:`, or inside a sentence), provided it is an EXISTING image file.
# The old assertion pinned the pre-JAG-461 restriction (observation-only), so it
# now pins the CURRENT contract: a bare existing image path IS extracted, while
# a bare NON-image / missing path is never invented.
check("A2b a bare existing image path IS extracted (JAG-461 widening)",
      agent._extract_image_paths("%s\n" % _img) == [_img]
      and agent._extract_image_paths("look at this: %s please\n" % _img) == [_img],
      agent._extract_image_paths("%s\n" % _img))
check("A2c a bare path to a NON-image or missing file is never invented",
      agent._extract_image_paths("path: %s\n" % _txt_path) == []
      and agent._extract_image_paths("path: /nope/ghost.png\n") == [])

# ------------------------------------------- B: same owner as attachments --
_orig_vision = agent.model_supports_vision
try:
    agent.model_supports_vision = lambda _m: True
    _msgs = [{"role": "user", "content": "[harness] " + _obs_text}]
    _out = agent._inject_vision_blocks(_msgs, "deepseek:deepseek-flash")
    _content = _out[-1].get("content")
    check("B1 vision model receives image_url blocks from a tool observation",
          isinstance(_content, list) and any(
              b.get("type") == "image_url"
              and str(b.get("image_url", {}).get("url", "")).startswith("data:image/")
              for b in _content), _content)
    check("B2 the input message list is not mutated",
          isinstance(_msgs[-1].get("content"), str))

    agent.model_supports_vision = lambda _m: False
    _out = agent._inject_vision_blocks(_msgs, "text:only")
    _txt = _out[-1].get("content")
    check("B3 text-only model gets the explicit cannot-see note (no silent OCR)",
          isinstance(_txt, str) and "You CANNOT see these images" in _txt, _txt)
finally:
    agent.model_supports_vision = _orig_vision

# --------------------------------------------- C: fs.read on a textless photo --
from longrun.memory import docio  # noqa: E402
from longrun.tools import tools as _tools  # noqa: E402

# Put the image inside the workspace roots fs.read resolves against.
_ws_img_dir = os.path.join(REPO, ".longrun", "scratch")
os.makedirs(_ws_img_dir, exist_ok=True)
_ws_img = os.path.join(_ws_img_dir, "imgfile_test_photo.png")
with open(_ws_img, "wb") as f:
    f.write(PNG)

_orig_extract = docio.extract
try:
    docio.extract = lambda path, max_kb=0: {
        "text": None, "engine": "no text (image has no OCR text)",
        "ok": False, "quality": 0.0, "recommend_visual": True}
    _res = _tools._fs_read({"path": _ws_img, "workspace": REPO}, None)
    check("C1 fs.read of a textless PHOTO succeeds and carries its path",
          _res.get("ok") is True and _res.get("path") == _ws_img, _res)
    check("C2 the observation renders the `path:` line the extractor recognizes",
          ("path: " + _ws_img) in _tools.observation(
              dict(_res, tool="fs.read")), _tools.observation(dict(_res, tool="fs.read")))
finally:
    docio.extract = _orig_extract
    try:
        os.remove(_ws_img)
    except OSError:
        pass

# ----------------------------------------------- D: idempotent re-entry --
_orig2 = agent.model_supports_vision
try:
    agent.model_supports_vision = lambda _m: False
    _once = agent._inject_vision_blocks(
        [{"role": "user", "content": "[harness] " + _obs_text}], "text:only")
    _twice = agent._inject_vision_blocks(_once, "text:only")
    check("D1 text-only: a second pass does not stack a second vision note",
          _twice == _once, _twice)
    agent.model_supports_vision = lambda _m: True
    _v1 = agent._inject_vision_blocks(
        [{"role": "user", "content": "[harness] " + _obs_text}], "vision:model")
    _v2 = agent._inject_vision_blocks(_v1, "vision:model")
    _n1 = sum(1 for b in (_v1[-1].get("content") or []) if isinstance(b, dict) and b.get("type") == "image_url")
    _n2 = sum(1 for b in (_v2[-1].get("content") or []) if isinstance(b, dict) and b.get("type") == "image_url")
    check("D2 vision: a second pass does not duplicate image_url blocks",
          _n1 == 1 and _n2 == 1, (_n1, _n2))
finally:
    agent.model_supports_vision = _orig2

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
