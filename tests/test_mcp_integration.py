"""MCP entegrasyon testleri: gerçek server process'i başlatılır, bütün iletişim MCP protokolüyle yapılır.
API anahtarı gerekmez.
"""

import asyncio

from agent.mcp_client import KitchenMCPClient

EXPECTED_TOOLS = {"check_pantry", "search_recipes", "suggest_substitute",
                  "calculate_nutrition", "add_to_shopping_list", "cook_recipe"}


def _run(coro):
    return asyncio.run(coro)


def test_discovery_and_calls(tmp_path):
    async def go():
        async with KitchenMCPClient(env={"KITCHEN_DATA_DIR": str(tmp_path)}) as c:
            tools = await c.discover_tools()
            assert {t.name for t in tools} == EXPECTED_TOOLS
            assert all(t.description and t.input_schema.get("type") == "object" for t in tools)

            ok = await c.call_tool("check_pantry", {"ingredient": "milk"})
            assert ok.ok and '"found": true' in ok.text

            bad = await c.call_tool("calculate_nutrition", {"recipe_id": 99})
            assert not bad.ok and bad.error_kind == "tool_error" and "does not exist" in bad.text

            invalid = await c.call_tool("search_recipes", {"servings": "abc"})
            assert not invalid.ok  # şema doğrulaması MCP server tarafında

            unknown = await c.call_tool("no_such_tool", {})
            assert not unknown.ok
    _run(go())


def test_disabled_tool_is_not_discovered(tmp_path):
    """Tool discovery dinamik: server'da kapatılan tool, ajan kodu değişmeden listeden düşer."""
    async def go():
        async with KitchenMCPClient(env={"KITCHEN_DATA_DIR": str(tmp_path),
                                         "DISABLED_TOOLS": "suggest_substitute"}) as c:
            names = {t.name for t in await c.discover_tools()}
            assert names == EXPECTED_TOOLS - {"suggest_substitute"}
    _run(go())
