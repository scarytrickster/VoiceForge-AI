from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import BaseModel

from app.schemas.reservations import SlotRequest
from app.tools.reservations import (
    ReservationLookup,
    check_availability,
    get_reservation,
    prepare_reservation,
)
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
    needs_context: bool = False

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
        Tool(
            "check_availability",
            "Check a future 90-minute slot at fictional Moonrise Mango. Use Asia/Kolkata (+05:30).",
            SlotRequest, check_availability, needs_context=True,
        ),
        Tool(
            "prepare_reservation",
            "Create a pending request only when asked. No table is held. User must confirm via API.",
            SlotRequest, prepare_reservation, needs_context=True,
        ),
        Tool(
            "get_reservation",
            "Read one reservation by ID in this conversation.",
            ReservationLookup, get_reservation, needs_context=True,
        ),
    )
}

# Adding a registry entry never automatically grants an agent access to it.
TABLETALK_TOOLS = frozenset({
    "get_restaurant_hours", "get_restaurant_details",
    "check_availability", "prepare_reservation", "get_reservation",
})
