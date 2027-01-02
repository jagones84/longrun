#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (image attachments never degrade SILENTLY.) — pins wording/structure/call-shape in model, src/longrun/model; drift reddens it with the behaviour intact
"""b4f7e87b027e — image attachments never degrade SILENTLY.

2027-01-01 (operator mandate, after three WebUI screenshots): the harness observed
a PROXY (a note appended to the wire) instead of the OUTCOME (did the operator's
image reach the model at all, and did anybody say so?). Measured live: the session
answered about screenshots it never received and the operator only learned it from
the chat.

The contract this pins:
  * a session model that cannot read pixels, with a vision model CONFIGURED
    (`routing.vision_model`), gets a MACHINE CAPTION of each image injected as
    text with explicit provenance — never the "you cannot see" note;
  * with NO vision model configured, the turn keeps the JAG-461 note AND the
    harness raises a user-visible notice (harness.inject / inject_kind="vision")
    plus an autodebug entry — the capture is deterministic, never the model's own
    confession;
  * the WebUI renders inject_kind="vision" as a visible notice line.

Deterministic: no model, server, network or browser. The vision detector, the
caption surrogate and the event bus are patched in-memory and restored.
"""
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
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


import atexit
import shutil
import tempfile  # noqa: E402

# Isolate the data home BEFORE importing longrun (janitor 2027-01-02): this pin
# files real autodebug crossings (t-b/t-c); without LONGRUN_DATA_HOME they
# landed in the operator's live register on every direct run.
_TMP_HOME_ROOT = tempfile.mkdtemp(prefix="lr-b4f7-home-")
atexit.register(lambda: shutil.rmtree(_TMP_HOME_ROOT, ignore_errors=True))
HOME_TMP = os.path.join(_TMP_HOME_ROOT, "home")
os.makedirs(HOME_TMP, exist_ok=True)
os.environ["LONGRUN_DATA_HOME"] = HOME_TMP

from longrun.agent import agent as A  # noqa: E402
from longrun.core import events as EV  # noqa: E402
from longrun.model import routing  # noqa: E402
from longrun.util import paths as P  # noqa: E402

HTML = _read("webui", "assets", "app", "05-transcript.js")


def _img(tmp):
    p = os.path.join(tmp, "shot.png")
    with open(p, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
    return p


def _wire(paths):
    msg = "look at this\n- file: %s" % paths[0]
    return [{"role": "system", "content": "sys"},
            {"role": "user", "content": msg}]


class _Patch:
    """Patch attributes, restore them on exit (no global leakage between checks)."""

    def __init__(self, **pairs):
        self.pairs = pairs
        self.saved = {}

    def __enter__(self):
        for owner, attr, val in self.pairs["items"]:
            self.saved[(owner, attr)] = getattr(owner, attr)
            setattr(owner, attr, val)
        return self

    def __exit__(self, *a):
        for (owner, attr), val in self.saved.items():
            setattr(owner, attr, val)
        return False


def _patches(items):
    return _Patch(items=items)


def _text_of(msgs):
    c = msgs[-1].get("content")
    if isinstance(c, list):
        return " ".join(str(b.get("text") or "") for b in c if isinstance(b, dict))
    return str(c or "")


# ---------------------------------------------------------------- A: surrogate ----
with tempfile.TemporaryDirectory() as tmp:
    img = _img(tmp)
    A._VISION_NOTIFIED.clear()
    seen = []
    with _patches([
        (A, "model_supports_vision", lambda m: False),
        (A, "_vision_surrogate", lambda paths: [(paths[0], "A CHART titled 'cost', axis 0-100")]),
        (EV, "publish", lambda kind, **d: seen.append((kind, d))),
    ]):
        out = A._inject_vision_blocks(_wire([img]), "deepseek:deepseek-chat",
                                      sess={"id": "t-a", "messages": []})
    txt = _text_of(out)
    check("A1 a configured vision model yields a MACHINE CAPTION, not a refusal",
          "machine caption — not pixels" in txt
          and "A CHART titled 'cost'" in txt)
    check("A2 the surrogate turn does NOT tell the model it is blind",
          "You CANNOT see these images" not in txt)
    check("A3 the surrogate keeps a user-visible notice of the provenance",
          any(k == "harness.inject" and d.get("inject_kind") == "vision"
              for k, d in seen))
    check("A4 no autodebug is filed when the surrogate worked",
          not os.path.isdir(os.path.join(str(P.HOME_DIR), "autodebug"))
          or not [n for n in os.listdir(os.path.join(str(P.HOME_DIR), "autodebug"))
                  if "vision-attachment-not-delivered" in n and "t-a" in n])

# ------------------------------------------------------- B: no surrogate -> warn ----
with tempfile.TemporaryDirectory() as tmp:
    img = _img(tmp)
    A._VISION_NOTIFIED.clear()
    seen = []
    with _patches([
        (A, "model_supports_vision", lambda m: False),
        (A, "_vision_surrogate", lambda paths: None),
        (EV, "publish", lambda kind, **d: seen.append((kind, d))),
    ]):
        out = A._inject_vision_blocks(_wire([img]), "deepseek:deepseek-chat",
                                      sess={"id": "t-b", "messages": []})
    txt = _text_of(out)
    check("B1 with no vision model the JAG-461 note is kept verbatim",
          "You CANNOT see these images" in txt
          and "switch this session to a vision-capable model" in txt)
    notice = [d for k, d in seen if k == "harness.inject"
              and d.get("inject_kind") == "vision"]
    check("B2 the operator gets a VISIBLE notice (harness.inject/vision)",
          len(notice) == 1 and "cannot read image pixels" in str(notice[0].get("text")))
    reg = os.path.join(HOME_TMP, "autodebug")
    filed = [n for n in (os.listdir(reg) if os.path.isdir(reg) else [])
             if "vision-attachment-not-delivered" in n]
    check("B3 the harness files an autodebug entry from ITS OWN observation",
          bool(filed), "no autodebug entry under %s" % reg)
    if filed:
        body = open(os.path.join(reg, filed[0]), encoding="utf-8").read()
        check("B4 the entry is deterministic and carries the failure mode",
              "failure_mode_source: deterministic" in body
              and "failure_mode: incomplete_verification" in body)

# ------------------------------------------- C: unusable attachments still report ----
with tempfile.TemporaryDirectory() as tmp:
    img = _img(tmp)
    A._VISION_NOTIFIED.clear()
    seen = []
    with _patches([
        (A, "model_supports_vision", lambda m: True),
        (A, "_image_content_blocks", lambda text, paths: [{"type": "text", "text": text}]),
        (EV, "publish", lambda kind, **d: seen.append((kind, d))),
    ]):
        A._inject_vision_blocks(_wire([img]), "openrouter:google/gemini-3.8-flash",
                                sess={"id": "t-c", "messages": []})
    check("C1 a vision-capable model whose attachments all failed still warns",
          any(k == "harness.inject" and d.get("inject_kind") == "vision"
              for k, d in seen))

# ------------------------------------------------------------------ D: one home ----
check("D1 the vision role pins the surrogate model (config, never hardcoded)",
      callable(routing.vision_model))
check("D2 vision_model() is the public accessor over _vision_model",
      "def vision_model(config=None):" in _read("src", "longrun", "model", "routing.py")
      and "_vision_model(cfg)" in _read("src", "longrun", "model", "routing.py"))
check("D3 the WebUI renders inject_kind=vision as a visible notice line",
      'kind === "model-fallback" || kind === "vision"' in HTML)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
