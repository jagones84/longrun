#!/usr/bin/env python3
"""f1e54e1ff7e5 — the otlp export encoder turns local run spans into an otlp json document and validates the wire shape

Source: the carried gap `G-03` (2026-12-22 frontier, re-checked 2026-12-25).
`model/otel_tracing.py` records spans and `GET /api/runs/<id>/trace` serves them,
but only LOCALLY — there is no OTLP export, so an external collector cannot join.
`harness/checks/otlp_export.py` is the pure, report-only encoder half: local
span records in, an OTLP/JSON `resourceSpans` document out, reached through
`python3 forge.py otlp-export <action> FILE.json`. It performs no egress.

This pin fixes the contract:

  1. `FORMAT` is the group's result-format string; every verdict carries it;
  2. `to_unix_nano` reads ns / seconds / ms / ISO-8601 text, and 0 on a miss;
  3. `key_values` is ordered by key and types bool/int/float/string;
  4. `span` mints deterministic 32-hex trace / 16-hex span ids when none given;
  5. `export` builds the `resourceSpans` → `scopeSpans` → `spans` shape;
  6. `validate` accepts the encoder's own output and rejects a broken shape;
  7. the encoder never opens a socket (no egress);
  8. the CLI route exists and `cmd_harness` classifies the group as a round.

Anti-vacuity: `to_unix_nano` is exercised on junk (0) and on a real ISO stamp.

Deterministic: no server, no model, no network.
Run: python3 tests/acceptance/f1e54e1ff7e5_the_otlp_export_encoder_turns_local_run_spans_into_an_otlp_json_document_and_validates_the_wire_shape.py
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.mkdtemp(prefix="sf-1293-")
os.environ["LONGRUN_CONFIG_DIR"] = os.path.join(_tmp, "cfg")
os.environ["LONGRUN_SESSIONS_DIR"] = os.path.join(_tmp, "sessions")
os.makedirs(os.environ["LONGRUN_CONFIG_DIR"], exist_ok=True)
os.makedirs(os.environ["LONGRUN_SESSIONS_DIR"], exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.harness.checks import otlp_export as OE  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail else ""))


SPANS = [{"name": "turn", "ts": 1700000000, "end": 1700000001,
          "attributes": {"model": "x", "longrun.run_id": "run1"}, "status": "ok"}]

# ---- 0. anti-vacuity --------------------------------------------------------
check("self-test: junk time is zero", OE.to_unix_nano("nonsense") == 0)
check("self-test: an ISO stamp is read",
      OE.to_unix_nano("2020-01-01T00:00:00Z") == 1577836800000000000)

# ---- 1. contract ------------------------------------------------------------
check("FORMAT is a non-empty result-format string",
      isinstance(OE.FORMAT, str) and OE.FORMAT.strip() != "")
check("to_unix_nano reads ns, seconds and ms",
      OE.to_unix_nano(1700000000000000000) == 1700000000000000000
      and OE.to_unix_nano(1700000000) == 1700000000000000000
      and OE.to_unix_nano(1700000000000) == 1700000000000000000)
check("to_unix_nano returns 0 on a miss", OE.to_unix_nano(None) == 0)

# ---- 2. attributes ----------------------------------------------------------
kvs = OE.key_values({"b": 1, "a": "x"})
check("key_values is ordered by key", [k["key"] for k in kvs] == ["a", "b"], kvs)
check("key_values types bool/int/float/string",
      OE.key_values({"s": "x"})[0]["value"] == {"stringValue": "x"}
      and OE.key_values({"n": 5})[0]["value"] == {"intValue": "5"}
      and OE.key_values({"f": 1.5})[0]["value"] == {"doubleValue": 1.5}
      and OE.key_values({"b": True})[0]["value"] == {"boolValue": True})

# ---- 3. one span ------------------------------------------------------------
one = OE.span(SPANS[0], "run1")
check("span mints a 32-hex trace id and a 16-hex span id",
      len(one["traceId"]) == 32 and len(one["spanId"]) == 16, one)
check("span is deterministic for the same record",
      OE.span(SPANS[0], "run1") == one)
check("span keeps nanosecond start/end as strings",
      one["startTimeUnixNano"] == "1700000000000000000"
      and one["endTimeUnixNano"] == "1700000001000000000", one)
check("span carries the run id and an OK status",
      {"key": "longrun.run_id", "value": {"stringValue": "run1"}} in one["attributes"]
      and one["status"] == {"code": 1}, one)

# ---- 4. the document + its own validator ------------------------------------
doc = OE.export("run1", SPANS)
check("export carries the module FORMAT", doc["format"] == OE.FORMAT)
check("export builds resourceSpans -> scopeSpans -> spans",
      len(doc["resourceSpans"]) == 1
      and len(doc["resourceSpans"][0]["scopeSpans"]) == 1
      and len(doc["resourceSpans"][0]["scopeSpans"][0]["spans"]) == 1, doc)
v = OE.validate(doc)
check("validate accepts the encoder's own output",
      v["ok"] is True and v["spans"] == 1 and v["errors"] == [], v)
check("validate rejects an empty resourceSpans",
      OE.validate({"resourceSpans": []})["ok"] is False)
check("validate rejects a span with a bad trace id",
      OE.validate({"resourceSpans": [{"scopeSpans": [{"spans": [
          {"name": "s", "traceId": "zz", "spanId": "0" * 16,
           "startTimeUnixNano": "1", "endTimeUnixNano": "2"}]}]}]})["ok"] is False)

# ---- 5. no egress: the encoder opens nothing --------------------------------
import socket  # noqa: E402
_orig = socket.socket


def _boom(*a, **k):
    raise AssertionError("otlp_export opened a socket")


socket.socket = _boom
try:
    OE.export("run1", SPANS)
    OE.validate(OE.export("run1", SPANS))
    no_egress = True
finally:
    socket.socket = _orig
check("the encoder performs no egress", no_egress)

# ---- 6. the CLI route exists and is classified as a round group -------------
from longrun.core import forge  # noqa: E402

ap = forge._build_parser()
sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
check("forge.py exposes an otlp-export group", "otlp-export" in sub.choices)
cmd = sub.choices["otlp-export"].get_default("fn") if "otlp-export" in sub.choices else None
check("the otlp-export handler is a round group `cmd_harness` will list",
      cmd is not None
      and (getattr(cmd, "__doc__", "") or "").strip().startswith("Round "))
acts = ([a.choices for a in sub.choices["otlp-export"]._actions
         if getattr(a, "choices", None)] or [()])[0]
check("the group reaches span/export/validate",
      {"span", "export", "validate"} <= set(acts), acts)

print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
