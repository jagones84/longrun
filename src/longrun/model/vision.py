"""Vision captions for the knowledge base (JAG-490).

An image is only searchable through text. OCR (docling) covers screenshots,
scans and documents, but a PHOTO or a chart without labels yields little or no
text. When ``config/index.yaml ▸ image_caption_model`` names an
OpenAI-compatible vision model, this module asks it for a factual description
(including a verbatim transcription of any visible text) and the knowledge base
indexes that caption next to the OCR text.

Optional by design: an empty model ref, a missing key or any provider error
returns ``None`` and the caller keeps the OCR text. ``caption_ex`` returns the
SAME text plus the REASON when there is none — a caller that has to explain a
missing caption (`visual_verify`, the attachment notice) must name the real
cause instead of blaming "no description".
"""
import base64
import json
import mimetypes
import os
import socket
import urllib.error
import urllib.request

PROMPT = (
    "Describe this image for a searchable knowledge base. First transcribe ALL "
    "visible text verbatim (labels, numbers, titles, UI text). Then describe the "
    "subject, the layout and any chart/table/diagram with its values and axes. "
    "Be factual and specific; never invent details that are not visible."
)


def _scrub(text, limit=120):
    """`text` with any URL removed and bounded — a reason is surfaced, not logged."""
    s = str(text or "")
    for tok in s.split():
        if "://" in tok or tok.lower().startswith(("http", "www.")):
            s = s.replace(tok, "<url>")
    return s[:limit]


def _caption_max_tokens():
    """The caption completion budget, from the config home the ref comes from.

    A literal `400` used to sit in the request body below; measured live
    2027-01-01 on a real screenshot it cut the transcription mid-line, which is
    exactly the text a surrogate for a blind session has to deliver.
    """
    try:
        from longrun.memory import indexcfg
        raw = indexcfg.load_config().get("image_caption_max_tokens")
        if raw:
            return max(64, int(raw))
        return max(64, int(indexcfg.DEFAULT_CONFIG["image_caption_max_tokens"]))
    except Exception:  # noqa: BLE001 — a budget must never break a caption
        return 1200


def caption_ex(path, model, timeout=120, max_bytes=8 * 1024 * 1024, max_tokens=None):
    """`(text, reason)` for `path` — `reason` is "" on success, else WHY not.

    Never raises: a caption is an enhancement, never a failure. `caption()` used
    to swallow EVERY cause into a bare None, so a caller could not tell "no image
    support" from "the provider refused / timed out / answered nothing" —
    `visual_verify` then reported a caption that never came, and the attachment
    notice claimed an empty `routing.vision_model` that WAS configured.
    """
    if not model:
        return None, "no vision model configured (empty model ref)"
    if not path or not os.path.isfile(path):
        # the BASENAME only: a reason reaches the model prompt and the autodebug
        # register, so it must not leak the host's directory layout.
        return None, "unreadable: no such file %r" % (os.path.basename(str(path or "")),)
    if max_tokens is None:
        max_tokens = _caption_max_tokens()
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            return None, ("image too large: %d bytes over the %d byte cap"
                          % (size, max_bytes))
        mime = mimetypes.guess_type(path)[0] or "image/png"
        if not mime.startswith("image/"):
            return None, "not an image: %s" % (mime,)
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
    except Exception as exc:  # noqa: BLE001 — an unreadable file is a reason
        return None, "unreadable: %s" % (type(exc).__name__,)
    try:
        from longrun.model import providers
        ep = providers.endpoint(model)
    except Exception as exc:  # noqa: BLE001 — reported, never raised
        return None, "provider lookup failed: %s" % (type(exc).__name__,)
    if not ep:
        return None, ("no endpoint for model %r (not in config/providers.yaml)"
                      % (model,))
    url, headers, mid = ep
    body = {
        "model": mid,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url",
             "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}},
        ]}],
        "max_tokens": max_tokens,
        "temperature": 0.1,
    }
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        # the STATUS only: a URL or a raw reason can carry a key or a host name
        # and these strings now reach the prompt and the register.
        return None, "the provider answered HTTP %s" % (exc.code,)
    except (socket.timeout, TimeoutError):
        return None, "the provider timed out after %ss" % (timeout,)
    except urllib.error.URLError as exc:
        return None, "the provider is unreachable (%s)" % (
            type(exc.reason).__name__ if not isinstance(exc.reason, str)
            else _scrub(exc.reason),)
    except Exception as exc:  # noqa: BLE001 — a provider error is a reason
        return None, "the provider call failed: %s" % (type(exc).__name__,)
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None, "unreadable provider response: not a JSON object"
        choices = data.get("choices") or []
        first = choices[0] if choices else None
        msg = (first.get("message") or {}) if isinstance(first, dict) else {}
        if not isinstance(msg, dict):
            msg = {}
        text = msg.get("content")
        if isinstance(text, list):  # some providers return content blocks
            text = " ".join(str(b.get("text") or "") for b in text
                            if isinstance(b, dict))
        text = str(text or "").strip()
    except Exception as exc:  # noqa: BLE001 — a malformed answer is a reason
        # the whole parse is guarded: `caption()` must NEVER raise, and a
        # provider that answers HTML or a bare list is a real case.
        return None, "unreadable provider response: %s" % (type(exc).__name__,)
    if not text:
        return None, "the provider returned an empty response"
    return text, ""


def caption(path, model, timeout=120, max_bytes=8 * 1024 * 1024, max_tokens=None):
    """A vision-model description of ``path`` (or None). Never raises."""
    return caption_ex(path, model, timeout=timeout, max_bytes=max_bytes,
                      max_tokens=max_tokens)[0]
