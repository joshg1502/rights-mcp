from fastmcp import Client

from rights_mcp.server import mcp


async def test_server_connects() -> None:
    async with Client(mcp) as client:
        tools = await client.list_tools()
        assert isinstance(tools, list)
