from __future__ import annotations

from copy import deepcopy
from typing import Any

from jsonschema import Draft202012Validator, SchemaError, ValidationError
from jsonschema.protocols import Validator
from jsonschema.validators import validator_for
from langchain.tools import BaseTool, ToolException
from langchain_core.tools import ArgsSchema
from mcp import ClientSession
from mcp.types import Tool as MCPTool
from mcp_types import CallToolResult, TextContent
from pydantic import ConfigDict, PrivateAttr
from referencing import Registry
from referencing.exceptions import Unresolvable


class MCPToolWrapper(BaseTool):
    """Adapt MCP tools to LangChain while preserving their original JSON schemas."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    mcp_name: str

    session: ClientSession
    _validator: Validator = PrivateAttr()

    def model_post_init(self, context: Any) -> None:
        """Validate the MCP input schema and initialize its argument validator."""
        super().model_post_init(context)

        # Require a JSON Schema dictionary describing the tool's input parameters.
        if not isinstance(self.args_schema, dict):
            raise TypeError("MCP tools require a JSON Schema dictionary")
        # Keep a snapshot independent of later changes by the SDK or caller.
        schema: dict[str, Any] = deepcopy(self.args_schema)
        self.args_schema: ArgsSchema | None = schema
        dialect: str | None = schema.get("$schema")
        # A declared JSON Schema version must be a string, not None or another type.
        if "$schema" in schema and not isinstance(dialect, str):
            raise SchemaError("JSON Schema dialect must be a string")
        # Use Draft 2020-12 by default, but reject unsupported declared versions.
        validator_cls: type[Validator] = validator_for(
            schema, default=Draft202012Validator
        )
        if dialect is not None:
            # Modern versions use $id; older versions use id.
            supported_dialect: str = validator_cls.META_SCHEMA.get(
                "$id", validator_cls.META_SCHEMA.get("id", "")
            )
            if dialect.rstrip("#") != supported_dialect.rstrip("#"):
                raise SchemaError("Unsupported JSON Schema dialect")
        # Reject invalid schemas during initialization, before any tool calls.
        validator_cls.check_schema(schema)
        # Prepare input validation without automatically fetching external schemas.
        self._validator: Validator = validator_cls(schema, registry=Registry())

    def _run(self, **kwargs: Any) -> str:
        raise NotImplementedError("MCP tools are async-only. Please user ainvoke().")

    async def _arun(self, **kwargs: Any) -> str:
        try:
            self._validator.validate(kwargs)
        except ValidationError as exc:
            raise ToolException(
                f"Invalid arguments for {self.mcp_name}: {exc.message}"
            ) from exc
        except Unresolvable as exc:
            raise ToolException(
                f"Unresolvable JSON Schema reference for {self.mcp_name}"
            ) from exc

        result = await self.session.call_tool(self.mcp_name, kwargs)
        if not isinstance(result, CallToolResult):
            raise ToolException(f"unexpected MCP result for {self.mcp_name}")

        # only accept text content temporarily
        texts = [b.text for b in result.content if isinstance(b, TextContent)]
        output = "\n".join(texts) if texts else str(result)

        if result.is_error:
            raise

        return output


def wrap_mcp_tools(session: ClientSession, mcp_tools: list[MCPTool]) -> list[BaseTool]:
    wrap_tools: list[BaseTool] = []
    for tool in mcp_tools:
        wrap_tools.append(
            MCPToolWrapper(
                name=tool.name,
                description=tool.description or "",
                mcp_name=tool.name,  # replace by tool.name, need check next days
                session=session,
                args_schema=tool.input_schema,
            )
        )
    return wrap_tools
