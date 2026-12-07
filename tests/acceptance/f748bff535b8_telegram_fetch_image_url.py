#!/usr/bin/env python3
"""f748bff535b8 — Telegram turns an image URL into a REAL photo, not just a link preview.

The operator's report, third round: "ora la vedo nella webui ma in telegram no".
The WebUI draws the picture itself; Telegram was left to its own link-preview
scraper, which needs Open-Graph metadata on an HTML page and therefore does
nothing for a bare CDN image (`…/photo.jpeg?auto=compress&w=1200`). The fix is to
stop asking Telegram to guess: download the bytes ourselves and send a photo.

Asserted here:
  A) `_image_urls` recognises an image URL by its PATH (query stripped) — the very
     URL shape that produced no preview, and the exclusions that must stay links;
  B) `_fetch_image` REFUSES a non-image response even at HTTP 200 (an HTML error
     page is not a picture) and accepts real image bytes;
  C) `_send_local_images` uploads the DOWNLOADED file and removes the temp copy;
  D) a URL that fails to fetch is skipped in silence — the link still goes out;
  E) a local path still takes the disk door, unchanged.

Run: python3 tests/acceptance/f748bff535b8_telegram_fetch_image_url.py
"""
import io
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-v1657-")
for name, tail in {
    "LONGRUN_DATA_DIR": "data", "LONGRUN_CONFIG_DIR": "cfg",
    "LONGRUN_SESSIONS_DIR": "sessions", "LONGRUN_GRAPH_DIR": "graphs",
    "LONGRUN_EDITS_DIR": "edits", "LONGRUN_RUNS_DIR": "runs",
}.items():
    os.environ[name] = os.path.join(TMP, tail)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core.telegram import channel  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


# --- A. URL recognition (the reported shape + the exclusions) ---------------
THE_URL = "https://images.pexels.com/photos/16018052/pexels-photo-16018052.jpeg?auto=compress&cs=tinysrgb&w=1200"
check("the reported CDN URL (query after .jpeg) is recognised",
      channel._image_urls("ecco " + THE_URL) == [THE_URL],
      channel._image_urls("ecco " + THE_URL))
check("a plain image URL is recognised",
      channel._image_urls("https://x.test/a.png") == ["https://x.test/a.png"])
check("a .jpg inside a QUERY value is NOT an image URL",
      channel._image_urls("https://x.test/page?file=a.jpg") == [])
check("a PDF URL is NOT an image URL",
      channel._image_urls("https://x.test/doc.pdf") == [])
check("a local path is not returned by the URL door (it has its own)",
      channel._image_urls("/home/me/shot.png") == [])
check("several URLs are all found",
      len(channel._image_urls("https://a.test/1.png e https://b.test/2.jpeg?w=1")) == 2)

# --- B. _fetch_image sniffs the CONTENT, not the name ----------------------
PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40)
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 60


class FakeResp:
    def __init__(self, data, ctype):
        self._d = io.BytesIO(data)
        self.headers = {"Content-Type": ctype}

    def read(self, n=-1):
        return self._d.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_real_urlopen = channel.urllib.request.urlopen


def with_resp(data, ctype):
    channel.urllib.request.urlopen = lambda *a, **k: FakeResp(data, ctype)


try:
    with_resp(PNG, "image/png")
    got = channel._fetch_image(THE_URL)
    check("_fetch_image downloads a real PNG", bool(got) and os.path.getsize(got) > 0,
          got)
    if got:
        os.unlink(got)

    with_resp(JPG, "image/jpeg")
    got = channel._fetch_image(THE_URL)
    check("_fetch_image downloads a real JPEG", bool(got), got)
    if got:
        os.unlink(got)

    # THE trap: HTTP 200 carrying an HTML error page.
    with_resp(b"<!doctype html><html>403 Forbidden</html>", "text/html")
    check("_fetch_image REFUSES an HTML page served with 200",
          channel._fetch_image(THE_URL) is None)

    # No Content-Type at all: the magic bytes must still decide.
    with_resp(b"<!doctype html><html>nope</html>", "")
    check("_fetch_image refuses HTML even without a Content-Type",
          channel._fetch_image(THE_URL) is None)

    def boom(*a, **k):
        raise OSError("unreachable")

    channel.urllib.request.urlopen = boom
    check("_fetch_image returns None on a network error (never raises)",
          channel._fetch_image(THE_URL) is None)
finally:
    channel.urllib.request.urlopen = _real_urlopen

# --- C/D/E. the send door ------------------------------------------------


class FakeClient:
    def __init__(self):
        self.photos = []

    def send_photo(self, chat_id, photo_path, caption=None, reply_to=None):
        self.photos.append({"path": photo_path, "caption": caption,
                            "bytes": os.path.getsize(photo_path),
                            "existed": os.path.isfile(photo_path)})
        return {"ok": True}


fake = FakeClient()
channel._client = fake
try:
    # NB: `with_resp` is a PLAIN function that installs a fake urlopen — it is not
    # a context manager, so it is called, not used as a `with` block.
    with_resp(PNG, "image/png")
    channel._send_local_images(1, "guarda " + THE_URL)
    check("an image URL is UPLOADED as a photo", len(fake.photos) == 1, fake.photos)
    check("the upload carried real bytes",
          bool(fake.photos) and fake.photos[0]["bytes"] > 0, fake.photos)
    check("the temp file was REMOVED after the upload",
          bool(fake.photos) and not os.path.exists(fake.photos[0]["path"]))

    # A URL that cannot be fetched: silence, and no crash.
    fake2 = FakeClient()
    channel._client = fake2
    channel.urllib.request.urlopen = boom
    try:
        channel._send_local_images(1, "guarda " + THE_URL)
    except Exception as e:  # noqa: BLE001
        check("an unfetchable URL never raises", False, e)
    else:
        check("an unfetchable URL never raises", True)
    check("an unfetchable URL uploads nothing (the link remains)",
          fake2.photos == [], fake2.photos)
    channel.urllib.request.urlopen = _real_urlopen

    # E. a LOCAL path still works, and is NOT treated as a URL.
    fake3 = FakeClient()
    channel._client = fake3
    local = os.path.join(TMP, "shot.png")
    with open(local, "wb") as fh:
        fh.write(PNG)
    channel._send_local_images(1, "ecco " + local)
    check("a local path is still uploaded from disk", len(fake3.photos) == 1,
          fake3.photos)
    check("a local file is NOT deleted after the upload", os.path.isfile(local))
finally:
    channel._client = None

print("\nv1607: %d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
