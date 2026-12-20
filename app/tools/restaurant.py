"""Fictional restaurant details and the schedule used by reservations."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.core.restaurant import HOURS, LOCAL_ZONE

RESTAURANT = "Moonrise Mango (fictional demo)"


class HoursInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: Literal[
        "all", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
    ] = "all"


class DetailsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


async def get_restaurant_hours(day: str) -> dict:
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
