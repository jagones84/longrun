"""Promoted tool namespace: image — let the agent LOOK at an image file on disk.

Operator, 2026-12-31 (live session 65a627), verbatim: "se il modello riesce a
vedere l'immagine attached perché non usa la stessa subroutine per vedersela da
file? Non ha proprio senso questa differenza." A message ATTACHMENT and a path
written in PROSE both reach the turn as pixels; a path the agent finds with its
own tools (ls, read, a screenshot it just produced) could not. `image.view` is the
THIRD door: it resolves and validates the path and hands it back to the harness,
which delivers the pixels through the SAME subroutine as an attachment
(`agent._vision_delivery` — the same `model.imageprep` preparation of point B, the
same vision/surrogate/blind branch of the turn's model). There is no second
implementation: the tool returns the path, the TURN delivers the pixels, so the
image lands in the conversation exactly like an attachment.

Honest on every failure: a missing file, a relative path or a non-image file is
refused with the reason, and nothing is ever invented about the image.

2027-01-01 (mandate fsread-imageview): `fs.read` on an IMAGE lands here too — it
returns NO docio/OCR transcription, mirrors THIS tool's result shape (path +
observation) and redirects to `image.view`, so the two doors can never disagree
about the same need and the model's choice gives the same pixels either way.
"""
import os

from longrun.model import imageprep

TOOL_SCHEMAS = {
    "image.view": {
        "description": (
            "Look at an IMAGE FILE on disk and actually SEE it in this conversation, "
            "exactly like an image the user attached. Use it whenever you have a "
            "path to a picture — a screenshot you just made, a chart, a photo found "
            "with ls/glob — and need to describe or verify what it shows. The harness "
            "delivers the pixels to this turn; if this session's model cannot read "
            "images, a clearly-marked machine caption is delivered instead, and the "
            "tool says so. Only a real image file works: a missing path or a "
            "non-image file is refused honestly."
        ),
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute path of the image file to look at.",
            },
        },
        "required": ["path"],
        "approval": "auto",
    },
}


def execute(args, run_id=None, subtool=None):
    args = args or {}
    path = str(args.get("path") or "").strip()
    if not path:
        return {"ok": False, "error": "missing required argument: path"}
    if not os.path.isabs(path):
        return {"ok": False,
                "error": "path must be ABSOLUTE (got %r)" % path}
    if not os.path.isfile(path):
        return {"ok": False, "error": "no such file: %s" % path}
    if not imageprep.is_image(path):
        return {"ok": False,
                "error": ("not a viewable image: %s (known image types: %s)"
                          % (path, ", ".join(imageprep.IMAGE_EXTS)))}
    return {"ok": True, "path": os.path.abspath(path),
            "observation": ("looking at image %s — the harness attaches its pixels to "
                            "this turn; base your description on them only" % path)}
