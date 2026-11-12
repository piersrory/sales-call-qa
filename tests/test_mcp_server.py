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
    assert "date_of_sale" in instructions


def test_every_call_it_returns_carries_its_local_date_of_sale():
    async def schemas():
        async with Client(mcp) as client:
            return {t.name: t.output_schema for t in (await client.list_tools()).tools}

    text = str(asyncio.run(schemas()))
    assert text.count("date_of_sale") >= 2  # on search_calls' verdicts and on get_call
    assert "citation_in_force" in text  # verdicts say which clause they relied on
