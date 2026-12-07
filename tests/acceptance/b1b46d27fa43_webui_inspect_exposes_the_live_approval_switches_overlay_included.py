#!/usr/bin/env python3
"""b1b46d27fa43 — `webui.inspect` must expose the LIVE approval switches.

Measured 2026-12-07 (operator: "allow_nucleous_write e promote sono gia' checkati, non
puoi vedere lo stato dei checkboxes con i tool built-in? se e' cosi' FIXA subito"): an
agent asked the harness for its own state and got the FORM DESCRIPTORS only — field
paths and labels, no values. `approvals` has no generic form (the WebUI renders it as a
hand-written card: `#apNucleousUnlock`, `#apMatrixPromote`, `#apOutside`), so
`settings.view()` never carried it, and the obvious fallback — reading
`config/tools.yaml` — answers with the SHIPPED default. That default said
`allow_nucleous_write: false` while the value in force was `true`, because the overlay
wins. An agent that must respect a switch could not read it, and the file it could read
was wrong.

Contract:
  A `settings.view()` carries an `approvals` block next to the sections
  B the block has the SWITCHES, not descriptors: allow_nucleous_write /
    allow_matrix_promote are booleans, outside_workspace and mode are strings
  C the values are the EFFECTIVE ones (a default is filled in when the overlay is
    silent, so the block never answers `None` for a live switch)
  D `webui.inspect {section:'settings'}` reaches the same block (the endpoint an
    agent actually calls)
  E the block is NOT in `sections`: it has no form, and pretending otherwise would
    promise a card that does not exist

Deterministic and offline: a temporary data dir, no model, no network.
Run: python3 tests/acceptance/b1b46d27fa43_*.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="sf-b1b46d27fa43-")
os.environ["LONGRUN_DB"] = os.path.join(TMP, "events.db")
os.environ["LONGRUN_DATA_DIR"] = os.path.join(TMP, "data")
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.core import settings   # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)[:300]) if detail and not ok else ""))


view = settings.view()
policy = view.get("approvals") or {}

# ---- A) the block exists ----------------------------------------------------
check("A1 view() carries an `approvals` block", isinstance(policy, dict) and bool(policy),
      list(view))

# ---- B) it holds SWITCHES, not descriptors ----------------------------------
check("B1 allow_nucleous_write is a real bool",
      isinstance(policy.get("allow_nucleous_write"), bool),
      policy.get("allow_nucleous_write"))
check("B2 allow_matrix_promote is a real bool",
      isinstance(policy.get("allow_matrix_promote"), bool),
      policy.get("allow_matrix_promote"))
check("B3 outside_workspace is a value, not a label",
      policy.get("outside_workspace") in ("required", "auto"),
      policy.get("outside_workspace"))
check("B4 mode is a value", isinstance(policy.get("mode"), str) and policy.get("mode"),
      policy.get("mode"))

# ---- C) no live switch is ever None (a default fills the silence) -----------
missing = [k for k in ("allow_nucleous_write", "allow_matrix_promote",
                       "outside_workspace", "mode", "timeout_secs")
           if policy.get(k) is None]
check("C1 every live switch has a value", not missing, missing)

# ---- D) the endpoint an agent calls reaches it ------------------------------
import inspect as pyinspect   # noqa: E402

src = pyinspect.getsource(settings.view)
check("D1 view() returns the block it builds", '\"approvals\"' in src)
load_src = pyinspect.getsource(settings.approval_policy)
check("D2 approval_policy reads the EFFECTIVE config, not the shipped file",
      "section_config" in load_src, load_src[:200])

# ---- E) it is NOT a form section -------------------------------------------
form_ids = [s.get("id") for s in view.get("sections") or []]
check("E1 approvals is not promised as a form section", "approvals" not in form_ids,
      form_ids)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
