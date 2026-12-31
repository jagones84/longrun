"""Look at a rendered artifact with the configured vision model, and record it.

2027-01-01 (operator mandate, Case 2). The COMMIT of a visual artifact
(`harness/checks/visual_gate.py` owns the rule) requires that somebody actually
LOOKED at the render. This is that act: it spends ONE vision-model call on the
rendered image, records the description as the evidence, and refuses loudly when
no vision model is configured — a blind session must never "verify" a render.

It lives in `harness/execution/` because it SPENDS TOKENS (the module that owns
the pure verdict stays import-free of the app).

    python3 -m longrun.harness.execution.visual_verify \
        --artifact docs/diagrams/longrun-architecture.html \
        --image /tmp/render.png --note "high-level page, blocks readable"

    python3 -m longrun.harness.execution.visual_verify --list
"""
import argparse
import json
import os
import sys


def _vision_ref():
    from longrun.model import routing
    return routing.vision_model()


def run(artifacts, image, note="", data_dir=None):
    """(row, error). `error` is a human reason when the look could NOT happen."""
    from longrun.harness.checks import visual_gate as vg
    art = vg.visual_artifacts(artifacts) or list(artifacts or [])
    if not art:
        return None, "no artifact given (--artifact, repeatable)"
    ref = ""
    try:
        ref = str(_vision_ref() or "")
    except Exception:  # noqa: BLE001 — a config read must not crash the CLI
        ref = ""
    if not ref:
        return None, ("no vision model is configured (`routing.vision_model` is "
                      "empty): a render can NOT be verified from a blind session. "
                      "Pin a `vision` role in config/routing.yaml (or "
                      "config/index.yaml image_caption_model) and re-run.")
    if not image:
        return None, ("--image <render.png> is required: the gate needs an actual "
                      "rendered image that a vision model can look at.")
    from longrun.model import vision
    caption = ""
    try:
        caption = str(vision.caption(image, ref) or "").strip()
    except Exception:  # noqa: BLE001 — reported, never raised
        caption = ""
    if not caption:
        return None, ("the vision model %r returned no description for %s — the "
                      "render was NOT verified" % (ref, image))
    row = vg.record(art, viewer=ref, note=(note + "\n" + caption).strip(),
                    image=image, data_dir=data_dir)
    return row, None


def main(argv=None):
    ap = argparse.ArgumentParser(description="look at a render, record the evidence")
    ap.add_argument("--artifact", action="append", default=[],
                    help="visual artifact being committed (repeatable)")
    ap.add_argument("--image", default="", help="the rendered image that was looked at")
    ap.add_argument("--note", default="", help="what the viewer concluded")
    ap.add_argument("--list", action="store_true", help="print the evidence rows")
    ap.add_argument("--data-dir", default="", help="override the data dir (tests)")
    args = ap.parse_args(argv)
    data_dir = args.data_dir or None
    if args.list:
        from longrun.harness.checks import visual_gate as vg
        print(json.dumps(vg.load(data_dir), indent=1))
        return 0
    row, err = run(args.artifact, args.image, note=args.note, data_dir=data_dir)
    if err:
        print("REFUSED: " + err, file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, "recorded": row.get("artifacts"),
                      "viewer": row.get("viewer")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
