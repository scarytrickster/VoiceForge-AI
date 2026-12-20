"""Fictional restaurant details and the schedule used by reservations."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.core.restaurant import HOURS, LOCAL_ZONE, schedule_for

RESTAURANT = "Moonrise Mango (fictional demo)"


class HoursInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    local_date: date | None = None
    day: Literal[
        "all", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
    ] = "all"


class DetailsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


async def get_restaurant_hours(day: str, local_date: date | None = None) -> dict:
    if local_date is not None:
        return {"restaurant": RESTAURANT, **schedule_for(local_date)}
    return {
        "restaurant": RESTAURANT,
        "timezone": LOCAL_ZONE.key,
        "hours": HOURS.copy() if day == "all" else {day: HOURS[day]},
    }


async def get_restaurant_details() -> dict:
    return {
        "restaurant": RESTAURANT,
        "address": "17 Lantern Lane, Example Town (fictional)",
        "cuisine": "Coastal Indian",
        "features": ["Vegetarian options", "Outdoor seating"],
    }
