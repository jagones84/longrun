#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (the vision caption budget is CONFIG, not a hardcoded 400.) — pins wording/structure/call-shape in model, src/longrun/model; drift reddens it with the behaviour intact
"""3be3e6d58378 — the vision caption budget is CONFIG, not a hardcoded 400.

2027-01-01 (operator mandate, case A). Measured LIVE while proving the surrogate
end to end: with a real vision model configured, a fresh BLIND session received the
machine caption and answered "(1) Vertically arranged colored indicator bars (green
for added…) — the caption TRUNCATES there". The transcription stopped mid-line
because `model/vision.py` sent a literal `max_tokens: 400`. The surrogate exists to
deliver the text of the operator's image, so it delivered less than the image held —
and a hardcoded parameter is forbidden in this repo regardless.

Contract:
  * `image_caption_max_tokens` lives in `memory/indexcfg.DEFAULT_CONFIG` (the config
    home that already owns `image_caption_model`) and in `config/index.yaml`
    plus its shipped example, in sync;
  * `vision.caption` resolves the budget from config — no literal in the body;
  * a configured value is honoured verbatim; an absent key falls back to the
    defaults home (never to a bare number in the request).

Deterministic: no model, server or network — the provider endpoint and the HTTP
call are patched in-memory and restored.
"""
import io
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + (("  :: " + str(detail)) if detail and not ok else ""))


def _read(*parts):
    with io.open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


from longrun.memory import indexcfg  # noqa: E402
from longrun.model import providers  # noqa: E402
from longrun.model import vision as V  # noqa: E402

VISION_SRC = _read("src", "longrun", "model", "vision.py")
YAML = _read("config", "index.yaml")
EXAMPLE = _read("config", "examples", "index.example.yaml")

# ------------------------------------------------------------ A: one home, in sync ----
check("A1 the config-defaults home owns the budget",
      int(indexcfg.DEFAULT_CONFIG.get("image_caption_max_tokens") or 0) > 400)
check("A2 the real config carries the key",
      "image_caption_max_tokens:" in YAML)
check("A3 the SHIPPED EXAMPLE carries the same key (structure parity)",
      "image_caption_max_tokens:" in EXAMPLE)


def _val(text):
    for ln in text.splitlines():
        if ln.startswith("image_caption_max_tokens:"):
            return ln.split(":", 1)[1].strip().strip('"').strip("'")
    return ""


check("A4 real config and example agree",
      _val(YAML) and _val(YAML) == _val(EXAMPLE))
check("A5 no literal 400 left in the request body",
      '"max_tokens": 400' not in VISION_SRC and '"max_tokens": max_tokens' in VISION_SRC)

# ------------------------------------------------------ B: the value is HONOURED ----
class _Resp:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps({"choices": [{"message": {"content": "described"}}]}).encode()


sent = {}


def _fake_urlopen(req, timeout=None):
    try:
        sent["body"] = json.loads(req.data.decode("utf-8"))
    except Exception:
        sent["body"] = {}
    return _Resp()


_orig_endpoint = providers.endpoint
_orig_urlopen = V.urllib.request.urlopen
_orig_cfg = indexcfg.load_config
import tempfile as _tf  # noqa: E402
_tmpdir = _tf.mkdtemp(prefix="captionbudget-")
tmp_png = os.path.join(_tmpdir, "probe.png")
try:
    with open(tmp_png, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
    providers.endpoint = lambda ref: ("http://fake/v1/chat/completions", {}, "mid")
    V.urllib.request.urlopen = _fake_urlopen

    indexcfg.load_config = lambda *a, **k: {"image_caption_max_tokens": 1777}
    V.caption(tmp_png, "openrouter:google/gemini-3.8-flash")
    check("B1 a CONFIGURED budget is sent verbatim (no clamp, no literal)",
          sent.get("body", {}).get("max_tokens") == 1777,
          sent.get("body", {}).get("max_tokens"))

    sent.clear()
    indexcfg.load_config = lambda *a, **k: {}
    V.caption(tmp_png, "openrouter:google/gemini-3.8-flash")
    check("B2 an ABSENT key falls back to the defaults home (never a bare number)",
          sent.get("body", {}).get("max_tokens") == int(
              indexcfg.DEFAULT_CONFIG["image_caption_max_tokens"]),
          sent.get("body", {}).get("max_tokens"))

    sent.clear()
    V.caption(tmp_png, "openrouter:google/gemini-3.8-flash", max_tokens=99)
    check("B3 an explicit caller override still wins (the seam stays usable)",
          sent.get("body", {}).get("max_tokens") == 99)
finally:
    providers.endpoint = _orig_endpoint
    V.urllib.request.urlopen = _orig_urlopen
    indexcfg.load_config = _orig_cfg
    try:
        os.remove(tmp_png)
    except OSError:
        pass

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
