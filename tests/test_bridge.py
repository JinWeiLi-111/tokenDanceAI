from copy import deepcopy
from typing import Any, Tuple
from unittest.mock import NonCallableMagicMock, create_autospec

import pytest
from jsonschema import SchemaError
from langchain.tools import ToolException
from mcp import ClientSession
from mcp_types import CallToolResult, TextContent, Tool

from tokendanceai.mcp.bridge import MCPToolWrapper, wrap_mcp_tools


def make_tool(
    schema: dict[str, Any],
) -> Tuple[NonCallableMagicMock, Tool, MCPToolWrapper]:
    """Create a test tool with a mocked session.

    During testing, awaiting session.call_tool returns a predefined result
    without executing the actual tool or making a real request.
    """
    session: NonCallableMagicMock = create_autospec(
        ClientSession,
        instance=True,
        spec_set=True,
    )
    session.call_tool.return_value = CallToolResult(
        content=[
            TextContent(type="text", text="hello"),
            TextContent(type="text", text="world"),
        ]
    )
    source = Tool(name="demo", description="d", input_schema=schema)
    return session, source, wrap_mcp_tools(session, [source])[0]


def test_schema_snapshot_preserves_nested_constraints():
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {"title": {"type": "string", "enum": ["hello"]}},
        "required": ["title"],
    }
    expected = deepcopy(schema)
    _, source, tool = make_tool(schema)
    assert tool.args_schema == expected
    assert tool.args_schema is not source.input_schema
    assert isinstance(tool.args_schema, dict)
    assert tool.args_schema is not source.input_schema["properties"]
    source.input_schema["properties"]["title"]["enum"].append("changed")
    assert tool.args_schema == expected


@pytest.mark.parametrize("arguments", [{}, {"title": None}, {"title": 3}])
async def test_invalid_arguments_fail_before_network(arguments):
    session, _, tool = make_tool(
        {
            "type": "object",
            "properties": {"title": {"type": "string"}},
            "required": ["title"],
        }
    )
    with pytest.raises(ToolException, match="Invalid arguments"):
        await tool.ainvoke(input=arguments)
    session.call_tool.assert_not_awaited()


async def test_valid_arguments_perserve_extras_and_omit_defaults():
    session, _, tool = make_tool(
        {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "count": {"type": "integer", "default": 10},
            },
            "required": ["title"],
        }
    )

    arguments = {"title": "hello", "extra": {"keep": True}}

    assert await tool.ainvoke(arguments) == "hello\nworld"
    session.call_tool.assert_awaited_once_with("demo", arguments)


def test_empty_schema_is_not_replaced_and_sync_is_forbidden():
    session, _, tool = make_tool({})
    assert tool.args_schema == {}
    with pytest.raises(NotImplementedError):
        tool.invoke({})
    session.call_tool.assert_not_awaited()


def test_invalid_schema_fails_at_wrapping():
    session: NonCallableMagicMock = create_autospec(
        ClientSession,
        instance=True,
        spec_set=True,
    )
    source = Tool(name="bad", input_schema={"type": "not-a-json-type"})
    with pytest.raises(SchemaError):
        wrap_mcp_tools(session, [source])
    session.call_tool.assert_not_awaited()
