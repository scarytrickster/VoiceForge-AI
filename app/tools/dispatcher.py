import asyncio

from fastapi import HTTPException
from pydantic import ValidationError

from app.core.config import settings
from app.core.timing import timing
from app.tools.registry import TOOLS
from app.tools.reservations import ToolContext

LOCAL_TIMEOUT = 2.0
DATABASE_TIMEOUT = 10.0


class ToolTimeout(TimeoutError):
    pass


class ToolError(Exception):
    """The proposed call was rejected or its handler failed."""


def validate_call(name, arguments, allowed, context):
    tool = TOOLS.get(name)
    if tool is None or name not in allowed or (tool.needs_context and context is None):
        raise ToolError("Tool not allowed")
    try:
        inputs = tool.arguments.model_validate_json(arguments, strict=True)
    except ValidationError:
        raise ToolError("Invalid tool arguments") from None

    return tool, inputs


async def dispatch(
    name: str, arguments: str, allowed: frozenset[str], context: ToolContext | None = None
) -> dict:
    tool, inputs = validate_call(name, arguments, allowed, context)
    try:
        budget = settings.tool_timeouts.get(name, DATABASE_TIMEOUT if tool.needs_context else LOCAL_TIMEOUT)
        async with asyncio.timeout(budget):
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
