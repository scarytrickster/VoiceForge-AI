import asyncio

from fastapi import HTTPException
from pydantic import ValidationError

from app.core.timing import timing
from app.tools.registry import TOOLS
from app.tools.reservations import ToolContext

TOOL_TIMEOUT = 2.0


class ToolTimeout(TimeoutError):
    pass


class ToolError(Exception):
    """The proposed call was rejected or its handler failed."""


async def dispatch(
    name: str, arguments: str, allowed: frozenset[str], context: ToolContext | None = None
) -> dict:
    tool = TOOLS.get(name)
    if tool is None or name not in allowed or (tool.needs_context and context is None):
        raise ToolError("Tool not allowed")
    try:
        inputs = tool.arguments.model_validate_json(arguments, strict=True)
    except ValidationError:
        raise ToolError("Invalid tool arguments") from None

    try:
        async with asyncio.timeout(TOOL_TIMEOUT):
            if tool.needs_context:
                with timing("db." + name):
                    return await tool.handler(context, inputs)
            return await tool.handler(**inputs.model_dump())
    except HTTPException as exc:
        if tool.needs_context and exc.status_code in (404, 409, 422):
            return {"error": exc.detail}
        raise ToolError("Tool execution failed") from None
    except TimeoutError:
        raise ToolTimeout from None
    except Exception:
        raise ToolError("Tool execution failed") from None
