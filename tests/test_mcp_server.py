import asyncio

from mcp import Client

from sales_call_qa.toolkit.mcp_server import mcp


def test_the_server_offers_three_read_only_tools_and_names_the_rubric():
    async def connect():
        async with Client(mcp) as client:  # in memory: no subprocess, no database
            return client.instructions, (await client.list_tools()).tools

    instructions, tools = asyncio.run(connect())
    assert {t.name for t in tools} == {"search_documents", "search_calls", "get_call"}
    assert all(t.annotations.read_only_hint for t in tools)
    assert "accurate_product_info" in instructions
    assert "date of sale" in instructions
