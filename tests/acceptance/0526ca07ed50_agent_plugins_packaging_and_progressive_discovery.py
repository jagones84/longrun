"""Agent Plugins packaging and progressive discovery (2026-12-16 WT)."""
from longrun.interop import agent_plugins as p


def test_validate_plugin_and_mcp():
    bad = p.validate_plugin({})
    assert bad["ok"] is False
    ok = p.validate_plugin({"name": "demo", "skills": [], "mcp": {}})
    assert ok["ok"] is True and ok["name"] == "demo"
    good = p.validate_mcp_entry({"name": "s", "type": "stdio", "command": "npx"})
    assert good["ok"] is True
    badt = p.validate_mcp_entry({"name": "s", "type": "grpc"})
    assert badt["ok"] is False
    missing = p.validate_mcp_entry({"name": "s", "type": "streamable-http"})
    assert missing["ok"] is False  # url required


def test_discovery_plan_defers():
    tools = [{"name": "a", "description": "A", "schema": {"type": "object"}},
             {"name": "b", "description": "B", "schema": {"type": "object"}}]
    plan = p.discovery_plan(tools, defer=["b"], cache_ttl_ms=60000)
    assert plan["prompt_tools"] == 2 and plan["full_schemas"] == 1
    assert plan["metadata"][0]["deferred"] is False
    assert plan["metadata"][1]["deferred"] is True
    assert plan["cache"] == {"ttlMs": 60000, "cacheScope": "tools/list"}


def test_validate_plugin_validates_mcp_entries():
    bad = p.validate_plugin({"name": "x", "mcp": [{"name": "s", "type": "grpc"}]})
    assert bad["ok"] is False and bad["errors"]
    bad2 = p.validate_plugin({"name": "x",
                              "mcp_servers": {"s1": {"type": "stdio"}}})
    assert bad2["ok"] is False  # stdio entry without command must not pass
    good = p.validate_plugin({"name": "x",
                              "mcp": [{"name": "s", "type": "stdio", "command": "npx"}]})
    assert good["ok"] is True


def test_empty_skills_list_is_not_empty_wrapper():
    out = p.validate_plugin({"name": "x", "skills": []})
    assert out["ok"] is True
    assert not any("empty wrapper" in w for w in out["warnings"])
