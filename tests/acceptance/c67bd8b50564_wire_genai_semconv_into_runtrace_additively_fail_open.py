#!/usr/bin/env python3
"""c67bd8b50564 — wire genai semconv into RunTrace additively fail-open

WHY: `model/genai_semconv` had no live caller ("pending-integration"). Wiring it
into the run-tracing owner `util/tracing.RunTrace` must be ADDITIVE and fail-open:
with the OTel SDK absent, the served `get_run_trace` fields must be unchanged and
a new `genai` block must appear.

Run: python3 tests/acceptance/c67bd8b50564_wire_genai_semconv_into_runtrace_additively_fail_open.py
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "src"))

from longrun.util import tracing  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name
          + ((" :: " + str(detail)) if detail and not ok else ""))


def test_semconv_method_maps_kind_and_model():
    rt = tracing.RunTrace("agent", goal="g", model="m", session=None)
    sc = rt.semconv()
    check("semconv agent -> invoke_agent", sc["span_name"] == "invoke_agent",
          sc.get("span_name"))
    check("semconv carries request model",
          sc["attributes"].get("gen_ai.request.model") == "m",
          sc.get("attributes"))


def test_tool_kind_maps_to_execute_tool():
    rt = tracing.RunTrace("tool")
    sc = rt.semconv()
    check("semconv tool -> execute_tool", sc["span_name"] == "execute_tool",
          sc.get("span_name"))


def test_get_run_trace_exposes_genai_without_losing_keys():
    rt = tracing.RunTrace("agent", goal="g", model="m", session=None)
    rt.tokens_in = 7
    rt.tokens_out = 3
    rt.finish("done")
    trace = tracing.get_run_trace(rt.id)
    check("get_run_trace returns a row", isinstance(trace, dict))
    # The new additive block.
    g = (trace or {}).get("genai")
    check("genai block present", isinstance(g, dict), g)
    check("genai input_tokens", (g or {}).get("input_tokens") == 7, g)
    check("genai output_tokens", (g or {}).get("output_tokens") == 3, g)
    # Pre-existing keys must survive unchanged.
    for key in ("run_id", "spans", "kind", "model", "tokens_in", "tokens_out",
                "status", "otel", "trace_id", "error", "manifest"):
        check("pre-existing key kept: " + key, key in (trace or {}), key)


if __name__ == "__main__":
    for _name, _fn in sorted(list(globals().items())):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("\n%d/%d PASS" % (sum(RESULTS), len(RESULTS)))
    sys.exit(0 if all(RESULTS) else 1)
