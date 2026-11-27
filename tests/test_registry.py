from contextlib import AsyncExitStack
from unittest.mock import AsyncMock, NonCallableMagicMock, create_autospec

from mcp import ClientSession, ListToolsResult, Tool

from tokendanceai.mcp.registry import MCPRegistry, _LiveClient
from tokendanceai.models.model import MCPServerConfig


async def test_invalidate_closes_cached_client(monkeypatch):
    session: NonCallableMagicMock = create_autospec(
        ClientSession, instance=True, spec_set=True
    )
    session.list_tools.return_value = ListToolsResult(
        tools=[
            Tool(name="test_tool", description="d", input_schema={}),
        ]
    )
    closed: AsyncMock = AsyncMock()
    stack: AsyncExitStack = AsyncExitStack()
    stack.push_async_callback(closed)
    live: _LiveClient = _LiveClient(session=session, _stack=stack)
    build: AsyncMock = AsyncMock(return_value=live)
    registry: MCPRegistry = MCPRegistry(cache_ttl=300)
    monkeypatch.setattr(registry, "_build_live", build)
    cfg = MCPServerConfig(
        user_id=1,
        name="blog",
        url="http://blog/mcp",
        transport="http",
        encrypted_api_token="unused-in-this-test",
        enabled=True,
    )

    try:
        tools = await registry.get_tools(user_id=1, server_configs=[cfg])
        again = await registry.get_tools(user_id=1, server_configs=[cfg])
        assert tools[0] is again[0]
        assert tools[0].args_schema == {}
        assert tools[0].name == "test_tool"
        build.assert_awaited_once_with(cfg)
        session.list_tools.assert_awaited_once_with()
        closed.assert_not_awaited()

        await registry.invalidate(user_id=1)
        closed.assert_awaited_once_with()
        assert (1, "blog") not in registry._clients
    finally:
        await stack.aclose()
