"""GenAI semconv span mapping and metric records (2026-12-16 WT)."""
import os as _os
import sys as _sys

# Battery runs this file as a plain script (no pytest/conftest): put src
# on sys.path ourselves, like the script-style pins do.
_sys.path.insert(0, _os.path.join(
    _os.path.dirname(_os.path.dirname(_os.path.dirname(
        _os.path.abspath(__file__)))), "src"))
from longrun.model import genai_semconv as g


def test_span_names():
    assert g.span_name("agent") == "invoke_agent"
    assert g.span_name("run") == "invoke_agent"
    assert g.span_name("tool_call") == "execute_tool"
    assert g.span_name("whatever") == "chat"


def test_attributes_allowlist():
    a = g.attributes(model="x", input_tokens=10, output_tokens=5,
                     finish_reasons=["stop"], run_id="run_1",
                     extra={"evil": 1, "gen_ai.token.type": "input"})
    assert a["gen_ai.request.model"] == "x"
    assert a["gen_ai.usage.input_tokens"] == 10
    assert "evil" not in a
    assert a["gen_ai.token.type"] == "input"


def test_metrics_and_join():
    m = g.metric_records(model="m", input_tokens=3, output_tokens=7, duration_ms=12.5)
    names = [r["name"] for r in m["records"]]
    assert "gen_ai.client.token.usage" in names
    assert "gen_ai.client.operation.duration" in names
    j = g.join_key(trace_id="a" * 32, run_id="run_9")
    assert j["key"] == "a" * 32 and j["source"] == "trace_id"
    j2 = g.join_key(trace_id="", run_id="run_9")
    assert j2["key"] == "run_9" and j2["source"] == "run_id"


def test_duration_metric_is_seconds():
    m = g.metric_records(model="m", duration_ms=2500)
    dur = [r for r in m["records"] if r["name"] == "gen_ai.client.operation.duration"]
    assert dur and dur[0]["value"] == 2.5  # OTel semconv defines the metric in seconds


def test_join_key_rejects_non_hex_trace_id():
    j = g.join_key(trace_id="z" * 32, run_id="run_9")
    assert j["source"] == "run_id" and j["key"] == "run_9"


if __name__ == "__main__":
    _failed = 0
    for _name, _fn in sorted(list(globals().items())):
        if _name.startswith("test_") and callable(_fn):
            try:
                _fn()
                print("PASS", _name)
            except Exception as _e:  # noqa: BLE001 — report and continue
                _failed += 1
                print("FAIL", _name, "::", _e)
    _sys.exit(1 if _failed else 0)
