#!/usr/bin/env python3
# PIN-LANE: quarantine (text-freeze) — WebUI SPA text contract (image preview is OPT-IN on both surfaces, and a local file travels as bytes.) — pins index.html + assets markup/CSS/JS text via _read_spa; deterministic battery has no browser (livetest owns rendered proof)
"""08754c896234 — image preview is OPT-IN on both surfaces, and a local file travels as bytes.

Operator, 2026-12-04: "voglio preview di immagini come url sia nella chat session deskto
che telegram, ed anche immagini png o di qualsiasi formato locali voglio vederle in
preview in chat se richiesto, e di default no solo come iperlink corretto che la apre".

Three properties, asserted without a browser and without network:

  A) WEBUI — the default is a HYPERLINK. `linkifyNodes` mints `.imglink` (the class
     `_inlineImages` turns into a thumbnail) ONLY when the answer asked for preview;
     a plain image URL/path stays `.weblink`/`.filelink`, i.e. a link that opens.
  B) WEBUI — asking is `[[img]]`/`[[preview]]` on one answer, or `/preview on` for the
     session; the marker is STRIPPED from the rendered body, so it never shows as tag
     text in the prose.
  C) TELEGRAM — `disable_preview` is no longer dropped: `_notify` forwards it, the
     client's `send_message` takes it, and a LOCAL path is uploaded with `sendPhoto`
     (multipart) because Telegram's servers cannot fetch a workspace path at all.

Run: python tests/acceptance/08754c896234_image_preview_optin.py
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _read_spa(_root):
    """index.html plus the extracted assets as one source string...

    The asset list is parsed from index.html itself (the <link> stylesheet and
    the ordered /assets/app/*.js module tags), wrapped in <style>/<script> tags
    so the text mirrors the pre-split inline layout."""
    import io as _io
    import re as _re
    with _io.open(os.path.join(_root, "webui", "index.html"), encoding="utf-8") as _f:
        _html = _f.read()
    _parts = [_html]
    _refs = _re.findall(r'<(?:script src|link rel="stylesheet" href)="(/assets/[^"]+)"', _html)
    for _rel in _refs:
        if not (_rel.endswith(".css") or "/assets/app/" in _rel):
            continue
        _p = os.path.join(_root, "webui", _rel.lstrip("/"))
        if os.path.exists(_p):
            with _io.open(_p, encoding="utf-8") as _f:
                _c = _f.read()
            _wrap = "script" if _rel.endswith(".js") else "style"
            _parts.append("<%s>\n%s</%s>" % (_wrap, _c, _wrap))
    return "\n".join(_parts)


def _spa_tmp(_root):
    """_read_spa() materialised as a temp file, for helpers that take a path."""
    import tempfile as _tf
    _fd, _p = _tf.mkstemp(suffix=".html")
    with os.fdopen(_fd, "w", encoding="utf-8") as _f:
        _f.write(_read_spa(_root))
    return _p

UI = _read_spa(REPO)
CHAN = open(os.path.join(REPO, "src", "longrun", "core", "telegram", "channel.py"),
            encoding="utf-8").read()
CLIENT = open(os.path.join(REPO, "src", "longrun", "core", "telegram", "client.py"),
              encoding="utf-8").read()

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


def block(text, start, end, span=3000):
    i = text.find(start)
    if i < 0:
        return ""
    j = text.find(end, i + len(start))
    return text[i:(j if j > 0 else i + span)]


LINKIFY = block(UI, "function linkifyNodes(", "function linkifyFiles(")
RENDER = block(UI, "function renderAnswerBubble(", "let _mdRaf")

# --- A. the hyperlink DEFAULT --------------------------------------------
check("linkifyNodes takes the opt-in flag", "function linkifyNodes(root, wantPreview)" in UI)
check("an unflagged call means NO preview",
      "wantPreview = !!wantPreview;" in LINKIFY)
# The two minting sites: an image becomes `.imglink` ONLY when wantPreview.
check("a URL image needs the flag to become a thumbnail",
      "_isImage(u) && wantPreview" in LINKIFY)
check("a LOCAL path image needs the flag too",
      "_isImage(p) && wantPreview" in LINKIFY)
check("without the flag an image URL stays a plain web link",
      'else { a.href = u; a.target = "_blank"' in LINKIFY)
check("without the flag an image path stays a file link",
      'else { a.className = "filelink"; a.dataset.p = p; }' in LINKIFY)

# --- B. HOW preview is asked for -----------------------------------------
check("the per-answer marker exists", "PREVIEW_MARK" in UI and "_previewRequested" in UI)
check("the marker covers [[img]]/[[preview]]/[[anteprima]]",
      "img|image|preview|anteprima" in UI)
check("the session switch is /preview on|off",
      "/^\\/preview" in UI)
check("the switch flips a session flag, not a server call",
      "_setPreviewAll(String(_pv[1]" in UI)
check("the marker is stripped from the rendered body",
      'replace(PREVIEW_MARK_G, "")' in UI)
check("PREVIEW_MARK is NON-global (a /g regex alternates .test())",
      "const PREVIEW_MARK = /" in UI and "const PREVIEW_MARK_G = /" in UI
      and not re.search(r"const PREVIEW_MARK = /[^\n]*/[a-z]*g", UI))
check("the bubble decides ONCE and passes it to linkify",
      "const wantPreview = _previewRequested(" in RENDER
      and "linkifyNodes(b, wantPreview)" in RENDER)

# --- C. TELEGRAM ----------------------------------------------------------
NOTIFY = block(CHAN, "def _notify(", "#: Tags our OWN formatters")
check("the client still takes disable_preview",
      "disable_preview=True" in CLIENT)
check("_notify FORWARDS the preview flag (the old bug: it was omitted)",
      "disable_preview=not preview" in NOTIFY)
check("a LOCAL image is uploaded, not linked",
      "def _send_local_images(" in CHAN and "send_photo(" in CHAN)
check("upload is gated on the marker, not always",
      "self.preview = bool(_PREVIEW_MARK.search(body))" in CHAN)
check("an unmarked answer stays plain links",
      "preview=False" in block(CHAN, "def _reply(", "if not text.strip()"))
check("sendPhoto is a real multipart build",
      "multipart/form-data; boundary=" in CLIENT and "def send_photo(" in CLIENT)
check("the upload refuses a non-file instead of raising",
      "os.path.isfile(path)" in CHAN)
check("upload errors never cost the message",
      CHAN.count("a photo must never cost") >= 1 or CHAN.count("must not stop the rest") >= 1)

print("\nv1604: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
