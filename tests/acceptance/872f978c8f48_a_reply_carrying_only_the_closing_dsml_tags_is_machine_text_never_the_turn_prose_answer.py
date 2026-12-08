#!/usr/bin/env python3
"""872f978c8f48 — a reply carrying only the CLOSING DSML tags is machine text, never the turn prose answer

WHY (measured 2026-12-08, session `architect`, turn
`ccddcfe030f74dd394fe002841bbdc7b`): asked to prove it had read a skill, the model
answered a prose line plus a HALF tool call — an invalid `{"action": "tool",
"shell.exec"}` and only the CLOSING half of its native envelope:

    La domanda "hai letto la skill?" merita una prova, non un'asserzione. ...
    {"action": "tool", "shell.exec"}</｜｜DSML｜｜parameter>
    </｜｜DSML｜｜invoke>
    </｜｜DSML｜｜calls>

Every classifier required `<` IMMEDIATELY followed by the marker, so `</｜｜DSML｜｜`
(a closing tag) matched nothing: `is_dsml`, `is_tool_markup` and
`looks_like_json_action` were all False. The harness therefore accepted the reply as
the model's PROSE ANSWER, the independent verifier judged the turn incomplete three
times, the closing allowance ran out, and the turn stopped "⏸ Stopped while still
working … 1 step(s) are still open" with `stop_reason="incomplete"` — a REPAIRABLE
malformed call reported to the operator as an unfinished answer, with the last real
work already done.

`textkit.is_dsml` now recognises a CLOSING marker too (`DSML_CLOSE`), so the reply
reaches the bounded "could not be parsed → emit plain JSON or prose" retry path
instead of being shipped as an answer, and `redact_dsml` keeps the markup out of the
model's own context.

Deterministic: source strings, no server, no model, no network.
Run: python3 tests/acceptance/872f978c8f48_a_reply_carrying_only_the_closing_dsml_tags_is_machine_text_never_the_turn_prose_answer.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="sf-872f978c8f48-")
for _k in ("CONFIG_DIR", "SESSIONS_DIR", "EDITS_DIR", "RUNS_DIR", "GRAPH_DIR", "ROLES_DIR"):
    os.environ["LONGRUN_" + _k] = os.path.join(TMP, _k)
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import server  # noqa: E402,F401 — resolve the agent<->server import cycle
from longrun.agent import agent as A  # noqa: E402
from longrun.util import textkit as TK  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


B = "\uff5c"                    # the full-width bar the DeepSeek build uses
M = B + B + "DSML" + B + B      # the marker token

# The EXACT reply of the measured turn (chat.final, session architect).
MEASURED = (
    'La domanda "hai letto la skill?" merita una prova, non un\'asserzione. '
    "Verifico il file e lo stato della battery insieme.\n"
    '{"action": "tool", "shell.exec"}</' + M + "parameter>\n"
    "</" + M + "invoke>\n"
    "</" + M + "calls>"
)

# A1 — the closing tag alone is markup, in every alphabet DSML_MARK accepts.
check("A1 the measured reply is DSML markup", TK.is_dsml(MEASURED) is True)
check("A2 is_tool_markup agrees (reply selection must not prefer it)",
      TK.is_tool_markup(MEASURED) is True)
check("A3 looks_like_json_action agrees (the loop repairs it instead of shipping it)",
      A.looks_like_json_action(MEASURED) is True)
check("A4 a closing tag in CORNER BRACKETS is markup too",
      TK.is_dsml("</\u300cDSML\u300d invoke>") is True)
check("A5 a closing tag with a single bar is markup too",
      TK.is_dsml("</|DSML| invoke>") is True)
check("A6 the invisible mark inside a closing marker is seen through",
      TK.is_dsml("</" + B + B + "\u200bDSML" + B + B + " invoke>") is True)

# A7 — redaction keeps the markup out of the model's own context.
check("A7 redact_dsml replaces the whole reply",
      TK.redact_dsml(MEASURED) == TK.REDACTED_DSML)

# B — the false positives the rule must NOT create.
PROSE = ("La batteria è verde: 1360/1360 test, e il servizio risponde 200. "
         "Il turno è chiuso con evidenza.")
check("B1 ordinary prose is not markup", TK.is_dsml(PROSE) is False)
check("B2 ordinary prose is still a prose answer",
      A.looks_like_json_action(PROSE) is False)
check("B3 a plain `<div>`/`</div>` is not markup",
      TK.is_dsml("scrivi </div> alla fine del template") is False)
check("B4 the word DSML without a marker is not markup",
      TK.is_dsml("the DSML dialect is documented in the prompt") is False)
check("B5 the pre-existing OPENING marker rule is unchanged",
      TK.is_dsml("esempio: <" + M + " invoke name=\"x\">") is True)

print("\n%d/%d PASS" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
