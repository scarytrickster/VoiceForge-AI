from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import BaseModel

from app.tools.restaurant import (
    DetailsInput,
    HoursInput,
    get_restaurant_details,
    get_restaurant_hours,
)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: type[BaseModel]
    handler: Callable[..., Awaitable[dict]]

    def definition(self) -> ToolDefinition:
        return ToolDefinition(self.name, self.description, self.arguments.model_json_schema())


TOOLS = {
    tool.name: tool for tool in (
        Tool(
            "get_restaurant_hours",
            "Look up fictional Moonrise Mango opening hours by lowercase weekday or all week.",
            HoursInput,
            get_restaurant_hours,
        ),
        Tool(
            "get_restaurant_details",
            "Look up fictional Moonrise Mango location, cuisine and features.",
            DetailsInput,
            get_restaurant_details,
        ),
    )
}

# Adding a registry entry never automatically grants an agent access to it.
TABLETALK_TOOLS = frozenset({"get_restaurant_hours", "get_restaurant_details"})
