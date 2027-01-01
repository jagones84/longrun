#!/usr/bin/env python3
"""8705842d500e — a settings save must be READ by the owner, not merely written.

2027-01-01 (battery reds d41e6865221b A1 + f523e771060d A1): `config/images.yaml`
(it landed 2027-01-01 with the turn-side image preparation) and the
`doc_review.*` keys of `config/docs.yaml` shipped with NO WebUI form, so the two
pins failed on leaves an operator could only edit by hand. Adding a form is half
the job: every other settings form writes a SPARSE OVERLAY beside the shipped
file (its comments stay), so a form whose owner still reads the base file alone
would be the exact "saved but not applied" defect the settings module was built
to kill.

This pin locks the LIVE half:
  A) `config/images.yaml` leaves are form fields, and a save reaches
     `imageprep.cfg()` (the module that prepares the turn's images);
  B) `docs.yaml doc_review.*` leaves are form fields, and a save reaches
     `docreview.load_config()` (the checker that decides every stamp honest);
  C) the index.yaml vision-caption budget is settable too;
  D) a second save MERGES: it never drops the key the first save wrote.

Deterministic: temp config/data dirs via LONGRUN_* env, no model, no network.
Run: python3 tests/acceptance/8705842d500e_*.py
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-8705-")
os.environ["LONGRUN_CONFIG_OVERLAY_DIR"] = os.path.join(TMP, "cfg")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
os.makedirs(os.environ["LONGRUN_CONFIG_OVERLAY_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_DATA_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))


try:
    from longrun.core import settings
    from longrun.core import docreview
    from longrun.model import imageprep
    from longrun.util import paths

    secs = settings.sections()
    img = next((s for s in secs if s["file"] == "images.yaml"), None)
    doc = next((s for s in secs if s["file"] == "docs.yaml"), None)
    check("A0 images.yaml has a settings section", img is not None)
    check("B0 docs.yaml has a doc_review settings section",
          doc is not None and doc.get("id") == "doc_review")

    # ---- A: an images save reaches the OWNER (imageprep.cfg) -----------------
    got = sorted(f["path"] for f in (img or {}).get("fields") or [])
    want = ["enabled", "jpeg_quality", "max_bytes", "max_side", "timeout_secs", "tool"]
    check("A1 every config/images.yaml leaf is a form field", got == want, got)

    _before = imageprep.cfg().get("max_side")
    r = settings.update({"file": "images.yaml", "values": {"max_side": 1024}})
    check("A2 the form accepts an images save", r.get("ok") is True, r.get("error"))
    check("A3 the OWNER sees the new value (imageprep.cfg, not just the file)",
          imageprep.cfg().get("max_side") == 1024, imageprep.cfg().get("max_side"))

    # ---- B: a doc_review save reaches the CHECKER ----------------------------
    dgot = sorted(f["path"] for f in (doc or {}).get("fields") or [])
    dwant = ["doc_review.cron", "doc_review.excluded", "doc_review.files",
             "doc_review.generated", "doc_review.register",
             "doc_review.threshold_commits"]
    check("B1 every doc_review leaf is a form field", dgot == dwant, dgot)

    _tb = docreview.load_config(paths.REPO_ROOT)["threshold"]
    r2 = settings.update({"file": "docs.yaml",
                          "values": {"doc_review.threshold_commits": 7}})
    check("B2 the form accepts a doc-review save", r2.get("ok") is True, r2.get("error"))
    _ta = docreview.load_config(paths.REPO_ROOT)["threshold"]
    check("B3 the CHECKER sees the new threshold (load_config, not just the file)",
          _ta == 7 and _tb != 7, "%s -> %s" % (_tb, _ta))

    # ---- C: the index.yaml vision-caption budget is settable -----------------
    idx_paths = [f["path"] for s in secs if s["file"] == "index.yaml"
                 for f in s["fields"]]
    check("C1 image_caption_max_tokens is a form field",
          "image_caption_max_tokens" in idx_paths)
    # C2: the field is not a decoration — a save must reach the module that
    # budgets the caption (indexcfg.load_config), the same live-save proof as A3/B3.
    from longrun.memory import indexcfg
    _cb = indexcfg.load_config().get("image_caption_max_tokens")
    r_cap = settings.update({"file": "index.yaml",
                             "values": {"image_caption_max_tokens": 900}})
    _ca = indexcfg.load_config().get("image_caption_max_tokens")
    check("C2 a caption-budget save reaches the owner (indexcfg.load_config)",
          r_cap.get("ok") is True and _ca == 900, "%s -> %s" % (_cb, _ca))

    # ---- C3: a SHIPPED routing role shadowed by a local overlay still has fields --
    # 2027-01-01: `routing.load_config()` layers config/routing.local.yaml, so a
    # role the SHIPPED routing.yaml declares (`vision`) vanished from the form
    # while the pin still walked the file's leaves.
    rpaths = [f["path"] for s in settings.sections() if s["file"] == "routing.yaml"
              for f in s["fields"]]
    shipped_roles = set()
    try:
        import yaml as _yaml
        with open(os.path.join(REPO, "config", "routing.yaml"), encoding="utf-8") as _fh:
            shipped_roles = set(((_yaml.safe_load(_fh) or {}).get("roles") or {}).keys())
    except Exception:
        pass
    # `subagent` is the ONE role this form deliberately omits: its model knobs
    # live in Settings ▸ Subagents (settings.DEDICATED owns roles.subagent.*).
    _miss = sorted(r for r in shipped_roles - {"subagent"}
                   if ("roles.%s.model" % r) not in rpaths)
    check("C3 every SHIPPED routing role has a form field (even if an overlay shadows it)",
          bool(shipped_roles) and not _miss, _miss)

    # ---- D: a second save MERGES (never drops the first key) ----------------
    r3 = settings.update({"file": "docs.yaml",
                          "values": {"doc_review.cron": "15 5 * * *"}})
    check("D1 a second doc-review save is accepted", r3.get("ok") is True, r3.get("error"))
    cfg = docreview.load_config(paths.REPO_ROOT)
    check("D2 the second save keeps the first key (sparse overlay MERGED)",
          cfg["threshold"] == 7 and cfg["cron"] == "15 5 * * *",
          (cfg["threshold"], cfg["cron"]))
    r4 = settings.update({"file": "images.yaml", "values": {"jpeg_quality": 70}})
    check("D3 an images save merges too (max_side survives)",
          r4.get("ok") is True and imageprep.cfg().get("max_side") == 1024
          and imageprep.cfg().get("jpeg_quality") == 70,
          (imageprep.cfg().get("max_side"), imageprep.cfg().get("jpeg_quality")))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("---")
ok = sum(results)
print("%d/%d PASS" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
