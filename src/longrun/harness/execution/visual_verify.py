"""Look at a rendered artifact with the configured vision model, and record it.

2027-01-01 (operator mandate, Case 2). The COMMIT of a visual artifact
(`harness/visual_gate.py` owns the rule) requires that somebody actually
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
import sys


def _vision_ref():
    from longrun.model import routing
    return routing.vision_model()


def run(artifacts, image, note="", data_dir=None, viewer=""):
    """(row, error). `error` is a human reason when the look could NOT happen.

    TWO honest ways to satisfy the gate (2027-01-01, mandate Case 2 — "screenshot
    del render guardato da un modello vision o DALL'UTENTE"):
      * default: the configured vision model looks at `image` and its description
        IS the evidence — a blind session with no vision model is refused;
      * `viewer` given: a NAMED LOOKER (the operator) states what was seen. Without
        this the gate is a dead end in a default config (`image_caption_model` is
        empty out of the box): a page could never be committed again, which is the
        very failure the mandate exists to prevent, inverted.
    """
    from longrun.harness import visual_gate as vg
    art = vg.visual_artifacts(artifacts) or list(artifacts or [])
    if not art:
        return None, "no artifact given (--artifact, repeatable)"
    who = str(viewer or "").strip()
    if who:
        row = vg.record(art, viewer=who, note=note, image=image, data_dir=data_dir)
        return row, None
    ref = ""
    try:
        ref = str(_vision_ref() or "")
    except Exception:  # noqa: BLE001 — a config read must not crash the CLI
        ref = ""
    if not ref:
        return None, ("no vision model is configured (`routing.vision_model` is "
                      "empty): a render can NOT be verified by a model from a blind "
                      "session. Either pin a `vision` role in config/routing.yaml "
                      "(or config/index.yaml image_caption_model), or record the "
                      "OPERATOR's own look with `--viewer <name>` after examining "
                      "the rendered result.")
    if not image:
        return None, ("--image <render.png> is required: the gate needs an actual "
                      "rendered image that a vision model can look at.")
    from longrun.model import vision
    caption, why = "", ""
    try:
        caption, why = vision.caption_ex(image, ref)
        caption = str(caption or "").strip()
    except Exception as exc:  # noqa: BLE001 — reported, never raised
        caption, why = "", "the caption call raised: %s" % (exc,)
    if not caption:
        # 2027-01-01 (autodebug 20270101-1220): the old message blamed the model
        # for "no description" while the real cause (HTTP 500, timeout, empty
        # answer, no endpoint) was swallowed — the gate's own remedy was a dead
        # end. Name WHICH.
        return None, ("the vision model %r could not describe %s: %s — the "
                      "render was NOT verified"
                      % (ref, image, why or "no reason reported"))
    row = vg.record(art, viewer=ref, note=(note + "\n" + caption).strip(),
                    image=image, data_dir=data_dir)
    return row, None


def main(argv=None):
    ap = argparse.ArgumentParser(description="look at a render, record the evidence")
    ap.add_argument("--artifact", action="append", default=[],
                    help="visual artifact being committed (repeatable)")
    ap.add_argument("--image", default="", help="the rendered image that was looked at")
    ap.add_argument("--note", default="", help="what the viewer concluded")
    ap.add_argument("--viewer", default="",
                    help="a NAMED human looker (e.g. 'operator:jagones84'): records "
                         "the operator's own look instead of a vision-model one")
    ap.add_argument("--list", action="store_true", help="print the evidence rows")
    ap.add_argument("--data-dir", default="", help="override the data dir (tests)")
    args = ap.parse_args(argv)
    data_dir = args.data_dir or None
    if args.list:
        from longrun.harness import visual_gate as vg
        print(json.dumps(vg.load(data_dir), indent=1))
        return 0
    row, err = run(args.artifact, args.image, note=args.note, data_dir=data_dir,
                   viewer=args.viewer)
    if err:
        print("REFUSED: " + err, file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, "recorded": row.get("artifacts"),
                      "viewer": row.get("viewer")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
