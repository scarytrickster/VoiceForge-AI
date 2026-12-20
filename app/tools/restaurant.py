"""Local fictional fixtures. No restaurant systems are contacted."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

RESTAURANT = "Moonrise Mango (fictional demo)"
HOURS = {
    "monday": "Closed",
    "tuesday": "12:00–21:00",
    "wednesday": "12:00–21:00",
    "thursday": "12:00–21:00",
    "friday": "12:00–22:00",
    "saturday": "11:00–22:00",
    "sunday": "11:00–20:00",
}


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
        "timezone": "Asia/Kolkata",
        "hours": HOURS.copy() if day == "all" else {day: HOURS[day]},
    }


async def get_restaurant_details() -> dict:
    return {
        "restaurant": RESTAURANT,
        "address": "17 Lantern Lane, Example Town (fictional)",
        "cuisine": "Coastal Indian",
        "features": ["Vegetarian options", "Outdoor seating"],
    }
