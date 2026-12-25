"""Internal model output for a booking in progress; never sent verbatim to customers."""
import re
from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.restaurant import LOCAL_ZONE
from app.schemas.reservations import SlotRequest


class BookingDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["book", "availability"]
    party_size: int | None = Field(ge=1, le=8, strict=True)
    local_date: date | None
    local_time: time | None

    def question(self) -> str | None:
        missing = []
        if self.party_size is None:
            missing.append("party size")
        if self.local_date is None:
            missing.append("date")
        if self.local_time is None:
            missing.append("time")
        if not missing:
            return None
        fields = " and ".join([", ".join(missing[:-1]), missing[-1]]) if len(missing) > 1 else missing[0]
        return f"What {fields} would you like?"

    def arguments(self) -> str:
        start = datetime.combine(self.local_date, self.local_time, LOCAL_ZONE)
        return SlotRequest(party_size=self.party_size, starts_at=start).model_dump_json()


def collecting_booking(messages) -> bool:
    if not messages:
        return False
    last_user = messages[-1]["content"].lower()
    if re.search(r"\b(book|reserve|prepare)\b.{0,30}\b(table|reservation|booking)\b", last_user):
        return True
    previous = next((m["content"] for m in reversed(messages[:-1]) if m["role"] == "assistant"), "")
    return previous.startswith("What ") and previous.endswith(" would you like?")
