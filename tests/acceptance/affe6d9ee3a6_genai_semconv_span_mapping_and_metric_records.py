"""GenAI semconv span mapping and metric records (2026-12-16 WT)."""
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
