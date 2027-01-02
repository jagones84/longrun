#!/usr/bin/env python3
"""7c3f9a1d2be4 — a failed vision caption NAMES its cause (autodebug 20270101-1220 / -1712)

`model/vision.caption` swallowed EVERY failure into a bare `None`: no endpoint,
HTTP 500, timeout, empty answer, unreadable file all looked identical to the
caller. Two consequences, both measured on trunk:

  * `harness/execution/visual_verify.run` reported "the vision model %r returned
    no description" — the gate's own documented remedy was a dead end, the
    operator could not tell a blind session from a provider that refused;
  * `agent._vision_surrogate` returned None on ANY failure, so `_vision_delivery`
    emitted the notice "no vision-capable model and no vision surrogate
    configured (`routing.vision_model` empty)" while `routing.vision_model()`
    WAS pinned to `openrouter:google/gemini-3.8-flash` — a factually false
    cause, which is why the class kept re-filing.

The contract this pin fixes:
  1. `vision.caption_ex(path, model)` -> `(text, reason)`; `caption()` delegates
     to it and still never raises (a caption is an enhancement);
  2. (a) a provider HTTP 500 / timeout puts the real reason in visual_verify's
     refusal, never "returned no description";
  3. (b) a text-only attachment path WITH a pinned vision role and a failing
     caption reports the caption FAILURE — never an empty config;
  4. (c) the healthy path still returns the caption and records the evidence row
     (and opens the gate).

Deterministic: no network, no model, no server. The home is redirected to a temp
dir BEFORE any longrun import, so the autodebug register write lands there and
never the operator's live `~/.longrun/autodebug`.
Run: python3 tests/acceptance/7c3f9a1d2be4_vision_caption_failure_names_the_real_provider_reason_and_the_attachment_notice_never_claims_an_empty_config.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-vision-reason-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.environ["LONGRUN_DATA_HOME"] = os.path.join(_tmp, "home")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(_tmp, "data")
for _k in ("LONGRUN_CONFIG_DIR", "LONGRUN_SESSIONS_DIR", "LONGRUN_DATA_HOME",
           "LONGRUN_DATA_DIR"):
    os.makedirs(os.environ[_k], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.model import vision as V  # noqa: E402
from longrun.model import routing  # noqa: E402
from longrun.harness.execution import visual_verify as VV  # noqa: E402
from longrun.harness import visual_gate as VG  # noqa: E402
from longrun.agent import agent as A  # noqa: E402
from longrun.core import events as EV  # noqa: E402

RESULTS = []
REF = "openrouter:google/gemini-3.8-flash"
HTML = "docs/diagrams/longrun-architecture.html"


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _png(tmp, name="render.png"):
    p = os.path.join(tmp, name)
    with open(p, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    return p


def _wire(path):
    return [{"role": "system", "content": "sys"},
            {"role": "user", "content": "look at this\n- file: %s" % path}]


def _text_of(msgs):
    c = msgs[-1].get("content")
    if isinstance(c, list):
        return " ".join(str(b.get("text") or "") for b in c if isinstance(b, dict))
    return str(c or "")


class _Patch:
    def __init__(self, items):
        self.items = items
        self.saved = {}

    def __enter__(self):
        for owner, attr, val in self.items:
            self.saved[(owner, attr)] = getattr(owner, attr)
            setattr(owner, attr, val)
        return self

    def __exit__(self, *a):
        for (owner, attr), val in self.saved.items():
            setattr(owner, attr, val)
        return False


# ---- 0. anti-vacuity: the accessor exists and caption() still never raises ----
check("0a caption_ex exists and is callable", callable(getattr(V, "caption_ex", None)))
check("0b caption() on a missing file is None, never an exception",
      V.caption(os.path.join(_tmp, "nope.png"), REF) is None)
_txt, _why = V.caption_ex(os.path.join(_tmp, "nope.png"), REF)
check("0c caption_ex names WHY a missing file gave nothing",
      _txt is None and "unreadable" in _why, _why)
_txt, _why = V.caption_ex(os.path.join(_tmp, "nope.png"), "")
check("0d an empty model ref is its own reason (not a provider error)",
      _txt is None and "no vision model configured" in _why, _why)

# ---- A: visual_verify names the provider reason, not 'no description' --------
with tempfile.TemporaryDirectory() as tmp:
    img = _png(tmp)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    with _Patch([(VV, "_vision_ref", lambda: REF),
                 (V, "caption_ex", lambda p, m, **k: (
                     None, "the provider answered HTTP 500 Internal Server Error"))]):
        row, err = VV.run([HTML], image=img, data_dir=data)
    check("A1 a provider HTTP 500 is REFUSED (no evidence row invented)",
          row is None and bool(err), err)
    check("A2 the refusal names the provider reason (HTTP 500)",
          "HTTP 500" in (err or ""), err)
    check("A3 the refusal no longer says 'returned no description'",
          "returned no description" not in (err or ""), err)
    check("A4 the refusal still names the model and the image",
          REF in (err or "") and img in (err or ""), err)

    with _Patch([(VV, "_vision_ref", lambda: REF),
                 (V, "caption_ex", lambda p, m, **k: (
                     None, "the provider timed out after 120s"))]):
        row_t, err_t = VV.run([HTML], image=img, data_dir=data)
    check("A5 a timeout is named as a timeout in the refusal",
          row_t is None and "timed out" in (err_t or ""), err_t)

# ---- B: text-only attachment with a PINNED vision role + failing caption -----
with tempfile.TemporaryDirectory() as tmp:
    img = _png(tmp)
    A._VISION_NOTIFIED.clear()
    seen = []
    with _Patch([
        (A, "model_supports_vision", lambda m: False),
        (routing, "vision_model", lambda *a, **k: REF),
        (V, "caption_ex", lambda p, m, **k: (
            None, "the provider answered HTTP 500 Internal Server Error")),
        (EV, "publish", lambda kind, **d: seen.append((kind, d))),
    ]):
        out = A._inject_vision_blocks(_wire(img), "deepseek:deepseek-chat",
                                      sess={"id": "t-vision-reason", "messages": []})
    txt = _text_of(out)
    check("B1 the turn is told the surrogate FAILED, with the reason",
          "HTTP 500" in txt, txt[-400:])
    check("B2 the notice never claims an EMPTY config (the role IS pinned)",
          "no vision surrogate configured" not in txt
          and "routing.vision_model` empty" not in txt, txt[-400:])
    check("B3 the model is still told plainly it cannot see (no invented pixels)",
          "You CANNOT see these images" in txt, txt[-400:])
    notice = [d for k, d in seen if k == "harness.inject"
              and d.get("inject_kind") == "vision"]
    check("B4 the operator gets a visible notice naming the caption failure",
          len(notice) == 1 and "HTTP 500" in str(notice[0].get("text")), notice)

    # a surrogate that is NOT configured at all still reports the empty-config case
    A._VISION_NOTIFIED.clear()
    seen2 = []
    with _Patch([
        (A, "model_supports_vision", lambda m: False),
        (routing, "vision_model", lambda *a, **k: ""),
        (EV, "publish", lambda kind, **d: seen2.append((kind, d))),
    ]):
        out2 = A._inject_vision_blocks(_wire(img), "deepseek:deepseek-chat",
                                       sess={"id": "t-vision-none", "messages": []})
    txt2 = _text_of(out2)
    notice2 = [d for k, d in seen2 if k == "harness.inject"
               and d.get("inject_kind") == "vision"]
    check("B5 with NO vision role the empty-config wording is still used",
          len(notice2) == 1
          and "no vision surrogate configured" in str(notice2[0].get("text")),
          notice2)
    check("B5b the no-surrogate turn keeps the JAG-461 note verbatim",
          "You CANNOT see these images" in txt2
          and "switch this session to a vision-capable model" in txt2, txt2[-300:])
    check("B6 the two cases are distinguishable (different text)",
          txt != txt2)

# ---- C: the healthy path still delivers the caption + the evidence row --------
with tempfile.TemporaryDirectory() as tmp:
    img = _png(tmp)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    CAP = "A CHART titled 'cost', axis 0-100"
    with _Patch([(VV, "_vision_ref", lambda: REF),
                 (V, "caption_ex", lambda p, m, **k: (CAP, ""))]):
        row, err = VV.run([HTML], image=img, note="looked", data_dir=data)
    check("C1 the healthy path records the evidence row (no error)",
          row is not None and err is None, err)
    check("C2 the caption IS the recorded evidence",
          CAP in str((row or {}).get("note") or ""), row)
    ok, why, _ = VG.gate([HTML], data_dir=data)
    check("C3 the recorded look OPENS the gate", ok is True, why)

    A._VISION_NOTIFIED.clear()
    with _Patch([
        (A, "model_supports_vision", lambda m: False),
        (routing, "vision_model", lambda *a, **k: REF),
        (V, "caption_ex", lambda p, m, **k: (CAP, "")),
        (EV, "publish", lambda kind, **d: None),
    ]):
        out3 = A._inject_vision_blocks(_wire(img), "deepseek:deepseek-chat",
                                       sess={"id": "t-vision-ok", "messages": []})
    txt3 = _text_of(out3)
    check("C4 the healthy surrogate still delivers the machine caption",
          CAP in txt3 and "machine caption" in txt3, txt3[-300:])

# ---- D: the REAL caption_ex parser (never mocked) never raises ----------------
from longrun.model import providers as _prov  # noqa: E402


class _Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body


with tempfile.TemporaryDirectory() as tmp:
    img = _png(tmp)
    for label, body in (("a bare JSON list", b"[1,2,3]"),
                        ("malformed JSON", b"<html>502</html>"),
                        ("a non-dict choice", b'{"choices": ["oops"]}'),
                        ("an empty choices list", b'{"choices": []}')):
        with _Patch([(V.urllib.request, "urlopen", lambda req, timeout=None, _b=body: _Resp(_b)),
                     (_prov, "endpoint", lambda ref: ("http://fake/v1/chat/completions", {}, "mid"))]):
            try:
                got = V.caption(img, REF)
                raised = None
            except Exception as exc:  # noqa: BLE001
                got, raised = None, exc
            check("D1 caption() never raises on %s (docio indexes it)" % label,
                  raised is None and got is None, raised)
            _t, _w = V.caption_ex(img, REF)
            check("D2 caption_ex names a reason for %s" % label, bool(_w), _w)

    # a healthy provider answer still yields the text
    with _Patch([(V.urllib.request, "urlopen", lambda req, timeout=None: _Resp(
            b'{"choices": [{"message": {"content": "a chart"}}]}')),
                 (_prov, "endpoint", lambda ref: ("http://fake/v1/chat/completions", {}, "mid"))]):
        _t, _w = V.caption_ex(img, REF)
    check("D3 a healthy provider answer yields the text and no reason",
          _t == "a chart" and _w == "", (_t, _w))

    # a reason never leaks the host directory layout or a URL
    _t, _w = V.caption_ex(os.path.join(tmp, "nope.png"), REF)
    check("D4 a missing-file reason carries the BASENAME, not the host path",
          tmp not in _w and "nope.png" in _w, _w)

# ---- E: a ONE-arg _vision_surrogate monkeypatch still works -------------------
with tempfile.TemporaryDirectory() as tmp:
    img = _png(tmp)
    A._VISION_NOTIFIED.clear()
    seen3 = []
    with _Patch([
        (A, "model_supports_vision", lambda m: False),
        (routing, "vision_model", lambda *a, **k: REF),
        (A, "_vision_surrogate", lambda paths: None),
        (EV, "publish", lambda kind, **d: seen3.append((kind, d))),
    ]):
        out4 = A._inject_vision_blocks(_wire(img), "deepseek:deepseek-chat",
                                       sess={"id": "t-vision-one-arg", "messages": []})
    check("E1 a one-arg _vision_surrogate patch still yields the generic notice",
          "You CANNOT see these images" in _text_of(out4), _text_of(out4)[-200:])

print("----")
print("%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
