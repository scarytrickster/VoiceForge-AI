import asyncio

from pydantic import ValidationError

from app.tools.registry import TOOLS

TOOL_TIMEOUT = 2.0


class ToolError(Exception):
    """The proposed call was rejected or its handler failed."""


async def dispatch(name: str, arguments: str, allowed: frozenset[str]) -> dict:
    tool = TOOLS.get(name)
    if tool is None or name not in allowed:
        raise ToolError("Tool not allowed")
    try:
        inputs = tool.arguments.model_validate_json(arguments, strict=True)
    except ValidationError:
        raise ToolError("Invalid tool arguments") from None

    try:
        async with asyncio.timeout(TOOL_TIMEOUT):
            return await tool.handler(**inputs.model_dump())
    except TimeoutError:
        raise
    except Exception:
        raise ToolError("Tool execution failed") from None
