"""Turn-side image preparation before an image reaches a vision model.

Why this exists
---------------
Measured live 2027-01-01 (session 65a627): ONE ~1.2 MB screenshot was injected
byte for byte as an `image_url` data URL. The reasoning model spent its whole
completion envelope reading the pixels — 309.5 s, 29 rounds, 646 k tokens for a
single "what time does the screenshot show" question. The bytes were the problem,
not the model: a screenshot of a UI is legible at ~1280 px and survives JPEG.

What it does (and what it never does)
-------------------------------------
`data_url(path)` turns an image file into the data URL a turn carries, preparing
it first: the longer side is scaled DOWN to `max_side` and the result is
re-encoded as JPEG at `jpeg_quality`. Preparation is BEST EFFORT on every axis:
  * `enabled: false`, a missing tool, a tool failure, a timeout, or a prepared
    image that is not actually smaller → the ORIGINAL bytes are used;
  * the file ON DISK is never modified (the tool writes a temp file that is
    deleted right after it is base64-encoded);
  * a path that is not a readable image returns None, so the caller can keep its
    own "cannot attach this" accounting.

Configuration (`config/images.yaml` + the gitignored `data/images.overlay.yaml` —
never hardcoded here):
  enabled        master switch; false = the raw file bytes are sent
  max_side       px on the longer side; a bigger image is scaled down to it
  jpeg_quality   1-100, JPEG quality of the re-encoded image
  max_bytes      hard cap on what may be attached at all
  tool           the scaler (ffmpeg by default)

The tool is a SYSTEM prerequisite, exactly like the `ffmpeg` the voice features
already require: none of it is installable through pip.
"""
import base64
import mimetypes
import os
import shutil
import subprocess
import tempfile
import threading

from longrun.util import paths

CFG_PATH = os.path.join(paths.REPO_ROOT, "config", "images.yaml")
OVERLAY_PATH = os.path.join(paths.DATA_DIR, "images.overlay.yaml")

DEFAULTS = {
    "enabled": True,
    # A screenshot is legible far below its capture resolution; 1280 keeps UI text
    # readable while cutting the pixel count of a 2560/3440-wide capture by ~75%.
    "max_side": 1280,
    "jpeg_quality": 80,
    # Unchanged from the pre-2027 cap the attach path always had (8 MiB).
    "max_bytes": 8 * 1024 * 1024,
    "tool": "ffmpeg",
    # A wedged scaler must never hold a turn: the turn falls back to the raw file.
    "timeout_secs": 20,
}

#: The extensions that make a file an IMAGE, in ONE place (2027-01-01, addendum
#: A+): the user-text scanner in `agent.py`, the attachment path and the
#: `image.view` tool all ask here, so a path the scanner delivers and a path the
#: tool accepts can never be two different sets.
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})


_cache = {"cfg": None, "sig": None}
_lock = threading.Lock()


def _yaml_load(text):
    try:
        import yaml
        return yaml.safe_load(text)
    except Exception:  # noqa: BLE001 — no parser means "no override", never a crash
        return {}


def _read_yaml(path):
    try:
        with open(path, encoding="utf-8") as f:
            return _yaml_load(f.read()) or {}
    except Exception:  # noqa: BLE001 — an unreadable file means "no value"
        return {}


def _sig():
    sig = []
    for path in (CFG_PATH, OVERLAY_PATH):
        try:
            st = os.stat(path)
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    return tuple(sig)


def _coerce(raw):
    """DEFAULTS <- `raw`, with the value checks the parameters actually need."""
    out = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in raw and raw[key] is not None:
            out[key] = raw[key]
    try:
        out["max_side"] = max(64, int(out["max_side"]))
    except (TypeError, ValueError):
        out["max_side"] = DEFAULTS["max_side"]
    try:
        out["jpeg_quality"] = min(100, max(1, int(out["jpeg_quality"])))
    except (TypeError, ValueError):
        out["jpeg_quality"] = DEFAULTS["jpeg_quality"]
    try:
        out["max_bytes"] = max(1024, int(out["max_bytes"]))
    except (TypeError, ValueError):
        out["max_bytes"] = DEFAULTS["max_bytes"]
    try:
        out["timeout_secs"] = max(1, int(out["timeout_secs"]))
    except (TypeError, ValueError):
        out["timeout_secs"] = DEFAULTS["timeout_secs"]
    out["enabled"] = bool(out["enabled"])
    out["tool"] = str(out["tool"] or DEFAULTS["tool"])
    return out


def cfg(reload=False):
    """Effective config: DEFAULTS <- config/images.yaml <- data overlay."""
    with _lock:
        sig = _sig()
        if not reload and _cache["cfg"] is not None and _cache["sig"] == sig:
            return dict(_cache["cfg"])
        base = _read_yaml(CFG_PATH) if sig[0] is not None else {}
        over = _read_yaml(OVERLAY_PATH) if sig[1] is not None else {}
        merged = dict(base) if isinstance(base, dict) else {}
        if isinstance(over, dict):
            merged.update(over)
        got = _coerce(merged)
        _cache.update(cfg=got, sig=sig)
        return dict(got)


def max_bytes(c=None):
    """The attach cap in bytes (the ONE owner of that number)."""
    return int((c or cfg()).get("max_bytes") or DEFAULTS["max_bytes"])


def max_bytes_mib(c=None):
    """The attach cap in MiB, for the human-readable note in the turn."""
    return max_bytes(c) // (1024 * 1024)


def is_image(path):
    """True when `path` names an EXISTING file with a known image extension.

    The ONE usability rule shared by every door that delivers pixels — a message
    attachment, a path written in prose, the `image.view` tool. Nothing is ever
    invented: a path with no file behind it, or a non-image extension, is False.
    """
    try:
        if not path or not os.path.isfile(path):
            return False
    except (TypeError, ValueError, OSError):
        return False
    return os.path.splitext(path)[1].lower() in IMAGE_EXTS


def _qscale(quality):
    """Map a 1-100 JPEG quality to ffmpeg's mjpeg `-q:v` scale (2 = best, 31 = worst).

    The operator-facing knob is the universal 1-100 one; the tool's scale is
    inverted, so the mapping lives here and nowhere else.
    """
    q = min(100, max(1, int(quality)))
    return max(2, min(31, int(round(31 - (q / 100.0) * 29))))


def _scale_filter(max_side):
    """Never upscale, never distort: only a longer side above `max_side` shrinks."""
    return ("scale='min(iw,%d)':'min(ih,%d)':force_original_aspect_ratio=decrease"
            % (max_side, max_side))


def prepare(path, c=None):
    """(mime, b64, info) for the PREPARED image, or None to use the original.

    `info` reports what happened (`prepared`, `bytes`, `raw_bytes`, `mime`) so the
    caller can measure the saving. None means "no preparation was applied" — a
    disabled config, a missing tool, a failed run, or an image that came out no
    smaller. It never means "the image is unusable".
    """
    c = c or cfg()
    if not c.get("enabled") or not path or not os.path.isfile(path):
        return None
    try:
        raw_bytes = os.path.getsize(path)
    except OSError:
        return None
    exe = shutil.which(str(c.get("tool") or "ffmpeg"))
    if not exe:
        return None
    fd, out = tempfile.mkstemp(prefix="longrun-img-", suffix=".jpg")
    os.close(fd)
    try:
        cmd = [exe, "-y", "-loglevel", "error", "-i", path,
               "-vf", _scale_filter(int(c.get("max_side") or DEFAULTS["max_side"])),
               "-q:v", str(_qscale(c.get("jpeg_quality"))), out]
        proc = subprocess.run(cmd, capture_output=True, timeout=float(c.get("timeout_secs") or 20))
        if proc.returncode != 0:
            return None
        size = os.path.getsize(out)
        # A prepared image that is not SMALLER is not an improvement: the original
        # is already the cheapest honest payload (a small, already-scaled JPEG).
        if size <= 0 or size >= raw_bytes:
            return None
        with open(out, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
    except Exception:  # noqa: BLE001 — preparation must never cost the attachment
        return None
    finally:
        try:
            os.remove(out)
        except OSError:
            pass
    return ("image/jpeg", b64,
            {"prepared": True, "mime": "image/jpeg", "bytes": size,
             "raw_bytes": raw_bytes,
             "max_side": int(c.get("max_side") or DEFAULTS["max_side"]),
             "jpeg_quality": int(c.get("jpeg_quality") or DEFAULTS["jpeg_quality"])})


def data_url(path, c=None):
    """The `image_url` data URL for `path` (prepared when that helps), else None.

    Returns `{"url", "mime", "bytes", "raw_bytes", "prepared"}` — the ONE way an
    image path becomes wire content, so preparation happens on every such path.
    """
    if not path or not os.path.isfile(path):
        return None
    c = c or cfg()
    got = prepare(path, c)
    if got:
        mime, b64, info = got
        return {"url": "data:%s;base64,%s" % (mime, b64),
                "mime": mime, "bytes": info["bytes"],
                "raw_bytes": info["raw_bytes"], "prepared": True}
    mime = mimetypes.guess_type(path)[0] or ""
    if not mime.startswith("image/"):
        return None
    try:
        raw_bytes = os.path.getsize(path)
        if raw_bytes > max_bytes(c):
            return None
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
    except OSError:
        return None
    return {"url": "data:%s;base64,%s" % (mime, b64), "mime": mime,
            "bytes": raw_bytes, "raw_bytes": raw_bytes, "prepared": False}
