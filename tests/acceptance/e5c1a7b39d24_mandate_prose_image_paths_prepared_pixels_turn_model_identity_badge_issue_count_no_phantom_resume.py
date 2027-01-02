#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — source-text contract (mandate 2027-01-01: prose image paths, PREPARED pixels, the) — pins wording/structure/call-shape in agent, core; drift reddens it with the behaviour intact
"""e5c1a7b39d24 — mandate 2027-01-01: prose image paths, PREPARED pixels, the
turn's real model identity, a badge equal to the issue list, no phantom resume.

Five defects measured live on session 65a627 (OBSPROBE):

  A  a path NAMED IN PROSE ("take that file /home/x/shot.png and look at it") was
     never extracted, so the model got no pixels and truthfully refused;
  B  a ~1.2 MB screenshot rode the turn byte for byte: 309.5 s / 29 rounds /
     646 k tokens for ONE question. The harness must PREPARE the image (scale the
     long side down, re-encode JPEG, config-driven) and must SAY so when the
     reasoning-only retry fires;
  C  the runtime block named the model but never said WHICH TURN it answers or
     whether it can see, so an agent called itself "DeepSeekChat" (a ref that
     answered an earlier turn);
  D  the badge read "2 issues" over a ONE-entry `issues` list;
  E  a turn that had ENDED normally was resumed after a restart as a phantom run
     ("[Harness restart] …", inflight record never closed).

Deterministic: no model, no network, no server. `ffmpeg`/`node` are used when
present (the shipped UI/JS and the real scaler are exercised); absent, the affected
checks say so instead of pretending.

Run: python3 tests/acceptance/e5c1a7b39d24_mandate_prose_image_paths_prepared_pixels_turn_model_identity_badge_issue_count_no_phantom_resume.py
"""
import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="mand-e5c1-")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(TMP, "sessions")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(TMP, "config")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _png(w, h, flat=False):
    """A real PNG: `flat` = one colour (tiny), else per-row pseudo-random pixels."""
    import random
    rnd = random.Random(20270101)
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        if flat:
            raw += bytes((90, 120, 160)) * w
        else:
            raw += rnd.randbytes(w * 3)
    def _chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _chunk(b"IEND", b""))


def _jpeg_size(blob):
    """(w, h) from a JPEG's SOFn frame header, or None."""
    i = 2
    while i + 9 < len(blob):
        if blob[i] != 0xFF:
            i += 1
            continue
        marker = blob[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            h, w = struct.unpack(">HH", blob[i + 5:i + 9])
            return w, h
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg = struct.unpack(">H", blob[i + 2:i + 4])[0]
        i += 2 + seg
    return None


# =============================== A: prose paths ==============================
from longrun.agent import agent  # noqa: E402

SHOT = os.path.join(TMP, "shot.png")
with open(SHOT, "wb") as _f:
    _f.write(_png(1600, 1000))
OTHER = os.path.join(TMP, "notes.txt")
with open(OTHER, "w", encoding="utf-8") as _f:
    _f.write("not an image")

check("A1 a path INSIDE A SENTENCE is extracted (the reported refusal)",
      agent._extract_image_paths("take that file %s and look at it" % SHOT) == [SHOT],
      agent._extract_image_paths("take that file %s and look at it" % SHOT))
check("A2 `- file: <path>` still works",
      agent._extract_image_paths("- file: %s\n\ndescribe this" % SHOT) == [SHOT])
check("A3 a bare path on its own line still works",
      agent._extract_image_paths("%s" % SHOT) == [SHOT])
check("A4 the same path twice in prose is de-duplicated",
      agent._extract_image_paths("see %s and again %s" % (SHOT, SHOT)) == [SHOT])
check("A5 a NON-EXISTENT path invents nothing",
      agent._extract_image_paths("look at %s please" % os.path.join(TMP, "ghost.png")) == [])
check("A6 a non-image path in prose invents nothing",
      agent._extract_image_paths("read %s and tell me" % OTHER) == [])
check("A7 a URL's tail is not read as a local path",
      agent._extract_image_paths("see https://host.test/dir/shot.png for context") == [])

# ==================== B: the harness PREPARES the pixels =====================
try:                        # absent on a checkout older than this mandate: the B
    from longrun.model import imageprep  # noqa: E402
except ImportError:         # checks then FAIL here instead of crashing the run, so
    imageprep = None        # the RED state of every pin stays readable.

_SHOT_RAW = os.path.getsize(SHOT)
_IMG_CFG = os.path.join(REPO, "config", "images.yaml")
_SHIPPED = _read(_IMG_CFG) if os.path.isfile(_IMG_CFG) else ""
check("B0 the knobs live in config/images.yaml (not in the code)",
      "max_side:" in _SHIPPED and "jpeg_quality:" in _SHIPPED
      and "_IMAGE_MAX_BYTES" not in _read(os.path.join(REPO, "src", "longrun",
                                                       "agent", "agent.py")))

if imageprep is None:
    for _n in ("B1 the config chain (DEFAULTS <- config/images.yaml <- overlay) "
               "is honoured",
               "B2 a heavy screenshot is PREPARED (JPEG) and STRICTLY smaller",
               "B3 the long side is scaled to the configured max_side (never up)",
               "B4 the ORIGINAL file on disk is untouched",
               "B5 a tiny image is NOT re-encoded (nothing gets bigger to no purpose)"):
        check(_n + " [no model/imageprep on this checkout]", False)
else:
    # an overlay must WIN over the shipped default: the ONE owner is the chain.
    _overlay = os.path.join(os.environ["LONGRUN_DATA_DIR"], "images.overlay.yaml")
    with open(_overlay, "w", encoding="utf-8") as _f:
        _f.write("max_side: 640\njpeg_quality: 70\n")
    check("B1 the config chain (DEFAULTS <- config/images.yaml <- overlay) is honoured",
          imageprep.cfg(reload=True).get("max_side") == 640
          and imageprep.cfg(reload=True).get("jpeg_quality") == 70,
          imageprep.cfg(reload=True))

    _FFMPEG = shutil.which(str(imageprep.cfg().get("tool") or "ffmpeg"))
    if not _FFMPEG:
        print("NOTE ffmpeg not found — the preparation checks cannot run here")
    else:
        _got = imageprep.data_url(SHOT)
        check("B2 a heavy screenshot is PREPARED (JPEG) and STRICTLY smaller",
              bool(_got) and _got["prepared"] and _got["mime"] == "image/jpeg"
              and _got["url"].startswith("data:image/jpeg;base64,")
              and _got["bytes"] < _SHOT_RAW,
              {"got": {k: v for k, v in (_got or {}).items() if k != "url"},
               "raw": _SHOT_RAW})
        _blob = base64.b64decode(_got["url"].split(",", 1)[1]) if _got else b""
        _dim = _jpeg_size(_blob) or (0, 0)
        check("B3 the long side is scaled to the configured max_side (never up)",
              max(_dim) <= 640 and max(_dim) == 640, _dim)
        check("B4 the ORIGINAL file on disk is untouched",
              os.path.getsize(SHOT) == _SHOT_RAW
              and open(SHOT, "rb").read(8) == b"\x89PNG\r\n\x1a\n")
        _small = os.path.join(TMP, "tiny.png")
        with open(_small, "wb") as _f:
            _f.write(_png(40, 30, flat=True))
        _sraw = os.path.getsize(_small)
        _sgot = imageprep.data_url(_small)
        check("B5 a tiny image is NOT re-encoded (nothing gets bigger to no purpose)",
              bool(_sgot) and _sgot["prepared"] is False
              and _sgot["bytes"] == _sraw and _sgot["mime"] == "image/png", _sgot)
        print("MEASURE image preparation: %d B -> %d B (%.1f%% of the original), "
              "max side %s" % (_SHOT_RAW, (_got or {}).get("bytes", 0),
                               100.0 * ((_got or {}).get("bytes", 0) / max(1, _SHOT_RAW)),
                               max(_dim) or "?"))

_orig_vision = agent.model_supports_vision
try:
    agent.model_supports_vision = lambda _m: True
    _msgs = [{"role": "user", "content": "take a look at %s for me" % SHOT}]
    _out = agent._inject_vision_blocks(_msgs, "deepseek:deepseek-flash")
    _content = _out[-1].get("content")
    check("B6 end to end: PROSE path -> multimodal blocks reach the turn",
          isinstance(_content, list) and any(
              b.get("type") == "image_url"
              and str(b.get("image_url", {}).get("url", "")).startswith("data:image/")
              for b in _content),
          [b.get("type") for b in _content] if isinstance(_content, list) else _content)
finally:
    agent.model_supports_vision = _orig_vision

_AGENT_SRC = _read(os.path.join(REPO, "src", "longrun", "agent", "agent.py"))
_TRANSCRIPT = _read(os.path.join(REPO, "webui", "assets", "app", "05-transcript.js"))
check("B7 a fired reasoning retry is announced to the operator (notice, not silent)",
      "def _reasoning_retry_notice(" in _AGENT_SRC
      and 'inject_kind="reasoning-retry"' in _AGENT_SRC
      and "_reasoning_retry_notice(sess, _why, model=model)" in _AGENT_SRC
      and '"reasoning-retry"' in _TRANSCRIPT)

# ================= C: the model identity of THIS turn + its vision ===========
from longrun.model import prompt as P  # noqa: E402
from longrun.model import rllm as _rllm  # noqa: E402

_orig_sv = _rllm.model_supports_vision
try:
    _rllm.model_supports_vision = lambda _m: True
    _txt = P.runtime_model_text({"id": "s-x", "model": "deepseek:deepseek-flash"},
                               "deepseek:deepseek-flash")
    check("C1 the block names the model of the CURRENT turn",
          "deepseek:deepseek-flash" in _txt
          and "model of the CURRENT turn" in _txt
          and "NOT yours to claim" in _txt, _txt)
    check("C2 the block states the vision capability of THIS turn",
          "VISION-CAPABLE" in _txt, _txt)
    _rllm.model_supports_vision = lambda _m: False
    _txt2 = P.runtime_model_text({"id": "s-x"}, "text:only")
    check("C3 a model that CANNOT see says so in the block",
          "NOT vision-capable" in _txt2, _txt2)
finally:
    _rllm.model_supports_vision = _orig_sv

# ================== D: the badge EQUALS the payload's issue list =============
_SETTINGS_JS = _read(os.path.join(REPO, "webui", "assets", "app", "17-settings-window.js"))
_i = _SETTINGS_JS.find("function renderDiagnostics(report) {")
_j = _SETTINGS_JS.find("\n}", _i)
_FN = _SETTINGS_JS[_i:_j + 2] if _i >= 0 else ""
check("D1 renderDiagnostics is in the served SPA", bool(_FN))
_NODE = shutil.which("node")
if not _NODE or not _FN:
    print("NOTE node unavailable — the badge is pinned by source rule only")
    # INTENT CHANGE 2027-01-01 (operator: the top-bar issue pill was too wide on a phone
    # — "va fatto a icona … sara il numero delle issue che appare e il colore giallo
    # rosso del numero"): the badge is an ICON carrying the COUNT, not the words
    # "1 issue". The count MUST still come from the payload's issues list (the point of
    # this pin), now through the ONE builder `_diagBadgeIcon(issueCount)`.
    check("D2 the badge counts the payload's issues list (source rule)",
          "const issueCount = issues.length;" in _SETTINGS_JS
          and "badge.innerHTML = _diagBadgeIcon(issueCount)" in _SETTINGS_JS
          and "const actionable = " not in _SETTINGS_JS)
else:
    _SHIM = """
function _mk(){ return {children:[], className:"", textContent:"", innerHTML:"",
  hidden:false, title:"", dataset:{}, style:{},
  classList:{add(){},remove(){},toggle(){}},
  setAttribute(){}, getAttribute(){return null},
  appendChild(c){this.children.push(c); return c;}, append(){},
  replaceChildren(){this.children=[];}, querySelector(){return null},
  querySelectorAll(){return [];}, addEventListener(){}, remove(){},
  focus(){}, click(){}}; }
const _ELS = {};
function $(id){ return _ELS[id] || (_ELS[id] = _mk()); }
const document = { createElement: () => _mk(), getElementById: (id) => $(id) };
const SETTINGS_CATS = [];
function _ageLabel(){ return "ago"; }
function esc(s){ return String(s); }
function itemCopyBtn(){ return _mk(); }
function openSettings(){}
"""
    def _badge(payload):
        # 2027-01-01: the badge icon has ONE builder (`_diagBadgeIcon`) — the shim must
        # carry it beside the renderer, or the badge cannot be exercised at all.
        _bi = _SETTINGS_JS.find("function _diagBadgeIcon(")
        _bic = _SETTINGS_JS.find("\n}", _bi)
        _BICON = _SETTINGS_JS[_bi:_bic + 2] if _bi >= 0 else ""
        js = (_SHIM + _BICON + _FN
              + "\nrenderDiagnostics(" + json.dumps(payload) + ");"
              + "\nconst b=$('settingsDiagBadge');"
              + "\nconsole.log(JSON.stringify({html:String(b.innerHTML),cls:String(b.className),hidden:!!b.hidden}));")
        out = subprocess.run([_NODE, "-e", js], capture_output=True, text=True, timeout=30)
        if out.returncode != 0:
            return {"error": out.stderr.strip()[:300]}
        return json.loads(out.stdout.strip())

    _one = {"ok": True, "summary": {"errors": 0, "warnings": 1, "info": 0,
                                    "actionable": 2},
            "issues": [{"code": "docs.review_overdue", "severity": "warning",
                        "title": "Doc review overdue", "message": "m",
                        "source": "Docs"}]}
    _r = _badge(_one)
    check("D2 the REPORTED bug: 1 warning / 1 issue in the list -> the badge shows the NUMBER 1",
          '>1<' in (_r.get("html") or "") and "warning" in (_r.get("cls") or "")
          and _r.get("hidden") is False, _r)
    _two = {"ok": True, "summary": {"errors": 0, "warnings": 0, "info": 0,
                                    "actionable": 0},
            "issues": [{"code": "a", "severity": "info", "title": "a", "message": "m"},
                       {"code": "b", "severity": "warning", "title": "b", "message": "m"}]}
    _r2 = _badge(_two)
    check("D3 two entries -> the number 2, whatever the counters say",
          '>2<' in (_r2.get("html") or "") and _r2.get("hidden") is False, _r2)
    _r3 = _badge({"ok": True, "summary": {"errors": 0, "warnings": 0, "info": 0},
                  "issues": []})
    check("D4 an empty list hides the badge", _r3.get("hidden") is True, _r3)

# ============== E: no resume for a turn the journal says is CLOSED ===========
from longrun.core import inflight as I  # noqa: E402
from longrun.core import events as E  # noqa: E402


def _reset():
    I.clear()
    for p in (I.STOP_MARK, I.RESUMED):
        try:
            os.remove(p)
        except OSError:
            pass


def _sess():
    return {"messages": [{"role": "user", "content": "do the thing"}],
            "interrupted": {"effect": "unknown_effect", "executed": 1,
                            "at": time.time()}}


# E1 — the durable record is closed on EVERY end-of-turn path, even when the
# in-memory registration is already gone (the case that left the phantom alive).
_reset()
_tok = object()
I.begin("s-end", _tok)
E.turn_end("s-end", _tok)
check("E1 turn_end closes the inflight record without the in-memory registration",
      "s-end" not in I.snapshot(), I.snapshot())

_reset()
_t_old, _t_new = object(), object()
I.begin("s-late", _t_new)
E.turn_end("s-late", _t_old)          # an OLDER turn finishing late
check("E2 an older turn's late end never drops a NEWER turn's record",
      "s-late" in I.snapshot(), I.snapshot())

# E3 — the journal's verdict gates the resume: CLOSED means no run, no message.
_reset()
I.begin("s-closed", object())
_notices = []
_orig_notify = getattr(I, "_notify_resume", None)
I._notify_resume = lambda sid: _notices.append(sid)
try:
    _delivered = []

    def _deliver(sid, text):
        _delivered.append((sid, text))
        return {"ok": True}

    _rep = I.recover(60, 10, load=lambda _s: _sess(), active=lambda _s: False,
                     deliver=_deliver,
                     journal=lambda **kw: [{"kind": "turn.ended", "ts": time.time()}])
    check("E3 a CLOSED turn resumes NOTHING and injects NOTHING",
          _rep["resumed"] == [] and not _delivered, _rep)
    check("E4 the skip names the journal's verdict",
          any("journal" in str(r.get("why")) for r in _rep["skipped"]), _rep["skipped"])
    check("E5 the stale liveness record is dropped, so the next boot cannot re-enter",
          "s-closed" not in I.snapshot(), I.snapshot())

    # E6 — the control: a genuinely OPEN turn (newest lifecycle event = chat.run)
    # still resumes, and now SAYS it is a resume.
    _reset()
    I.begin("s-open", object())
    _delivered.clear()
    _rep2 = I.recover(60, 10, load=lambda _s: _sess(), active=lambda _s: False,
                      deliver=_deliver,
                      journal=lambda **kw: [{"kind": "chat.run", "ts": time.time()}])
    check("E6 a genuinely OPEN turn still resumes",
          _rep2["resumed"] == ["s-open"] and len(_delivered) == 1, _rep2)
    check("E7 the resume is ANNOUNCED to the operator (never a silent turn)",
          _notices == ["s-open"], _notices)

    # E8 — no journal verdict at all keeps the previous behaviour (old transcripts).
    _reset()
    I.begin("s-old", object())
    _rep3 = I.recover(60, 10, load=lambda _s: _sess(), active=lambda _s: False,
                      deliver=_deliver, journal=lambda **kw: [])
    check("E8 no lifecycle event in the journal keeps the old behaviour",
          _rep3["resumed"] == ["s-old"], _rep3)
except Exception as _e:      # an older checkout: `journal=` / `_notify_resume` absent
    check("E3-E8 the journal gate and the resume notice exist on this checkout",
          False, _e)
finally:
    if _orig_notify is None:
        try:
            del I._notify_resume
        except AttributeError:
            pass
    else:
        I._notify_resume = _orig_notify

check("E9 the UI renders the post-restart resume as a NOTICE, not a normal turn",
      '"restart-resume"' in _TRANSCRIPT and '"restart-resume"' in _read(
          os.path.join(REPO, "src", "longrun", "core", "inflight.py")))

# ========= F: A+ — ONE vision subroutine, THREE doors (attachment, text, tool) ==
from longrun.tools import registry as _R  # noqa: E402
from longrun.tools import tools as _T  # noqa: E402

check("F1 the vision TOOL is registered and resolves to one canonical name",
      agent.VISION_TOOL == "image.view"
      and bool(_R.resolved_schema("image.view")[0])
      and _R.canonical_name("image.view") == "image.view", agent.VISION_TOOL)

_res = _T.execute("image.view", {"path": SHOT})
check("F2 the tool on a REAL image file hands the path back (ok, absolute)",
      bool(_res.get("ok")) and _res.get("path") == SHOT and not _res.get("error"), _res)
_res_missing = _T.execute("image.view", {"path": os.path.join(TMP, "ghost.png")})
check("F3 a MISSING path is an honest error, never a description",
      _res_missing.get("ok") is False and "no such file" in str(_res_missing.get("error")),
      _res_missing)
_res_nonimg = _T.execute("image.view", {"path": OTHER})
check("F4 a NON-IMAGE file is refused with the reason (nothing invented)",
      _res_nonimg.get("ok") is False and "not a viewable image" in str(_res_nonimg.get("error")),
      _res_nonimg)
_res_rel = _T.execute("image.view", {"path": "shot.png"})
check("F5 a RELATIVE path is refused (the tool cannot resolve the operator's cwd)",
      _res_rel.get("ok") is False and "ABSOLUTE" in str(_res_rel.get("error")), _res_rel)

# ONE subroutine: the prose/attachment door and the tool door both call
# `_vision_delivery`, and neither builds an image block of its own.
_ib = _AGENT_SRC[_AGENT_SRC.find("def _inject_vision_blocks("):
                 _AGENT_SRC.find("VISION_TOOL = ")]
_av = _AGENT_SRC[_AGENT_SRC.find("def _attach_tool_vision("):
                 _AGENT_SRC.find("def _last_user_text(")]
check("F6 BOTH doors call the SAME `_vision_delivery` (no second implementation)",
      "_vision_delivery(paths, model, sess)" in _ib
      and "_vision_delivery([path], model, sess)" in _av
      and "image_url" not in _ib and "image_url" not in _av)
check("F7 the loop wires the tool door into the observation it just appended",
      "_attach_tool_vision(msgs, tool, sub, model, sess)" in _AGENT_SRC
      and "def _is_vision_tool_item(" in _AGENT_SRC)

# Behavioural: the tool door really hands THIS turn the pixels — or the honest text.
_orig_vision2 = agent.model_supports_vision
try:
    agent.model_supports_vision = lambda _m: True
    _msgs = [{"role": "user", "content": "[harness] Observation for tool image.view:\n"
                                         "looking at image %s" % SHOT}]
    _out = agent._attach_tool_vision(_msgs, agent.VISION_TOOL,
                                     {"ok": True, "path": SHOT},
                                     "deepseek:deepseek-flash")
    _c = _out[-1].get("content")
    check("F8 door 3 delivers PIXELS through the same subroutine "
          "(prepared image_url block in the conversation)",
          isinstance(_c, list) and any(
              b.get("type") == "image_url"
              and str(b.get("image_url", {}).get("url", "")).startswith("data:image/")
              for b in _c),
          [b.get("type") for b in _c] if isinstance(_c, list) else _c)

    agent.model_supports_vision = lambda _m: False
    _orig_sur = agent._vision_surrogate
    agent._vision_surrogate = lambda _p: None       # no surrogate configured
    _msgs2 = [{"role": "user", "content": "looking at image %s" % SHOT}]
    _out2 = agent._attach_tool_vision(_msgs2, agent.VISION_TOOL,
                                      {"ok": True, "path": SHOT}, "text:only")
    _c2 = _out2[-1].get("content")
    agent._vision_surrogate = _orig_sur
    check("F9 a BLIND turn model is told plainly it cannot see (no invented pixels)",
          isinstance(_c2, str) and "You CANNOT see these images" in _c2, _c2)
finally:
    agent.model_supports_vision = _orig_vision2

_msgs3 = [{"role": "user", "content": "unchanged"}]
_out3 = agent._attach_tool_vision(_msgs3, agent.VISION_TOOL,
                                  {"ok": False, "error": "no such file: /nope.png"},
                                  "deepseek:deepseek-flash")
check("F10 a REFUSED tool result changes nothing (no delivery, no invention)",
      _out3[-1].get("content") == "unchanged", _out3[-1])

if not all(RESULTS):
    print("\nFAILED:")
    for _n, _ok in zip(range(len(RESULTS)), RESULTS):
        if not _ok:
            print("  check #%d" % _n)
print("\ne5c1a7b39d24: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
