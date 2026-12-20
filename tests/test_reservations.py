import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.restaurant import LOCAL_ZONE, validate_slot
from app.schemas.reservations import ReservationAction, SlotRequest
from app.tools.dispatcher import ToolError, dispatch
from app.tools.registry import TABLETALK_TOOLS, TOOLS

SATURDAY = datetime(2030, 1, 5, 11, tzinfo=LOCAL_ZONE)
BEFORE = SATURDAY - timedelta(days=10)


@pytest.mark.parametrize("size", [0, -1, 9, 1.5, "3", True])
def test_party_size(size):
    with pytest.raises(ValidationError):
        SlotRequest(party_size=size, starts_at=SATURDAY)


def test_timestamp_and_tool_validation():
    data = {"party_size": 4, "starts_at": SATURDAY.isoformat()}
    assert SlotRequest.model_validate_json(json.dumps(data), strict=True).starts_at == SATURDAY
    for value in ("2030-01-05T11:00:00", 1893848400, "1893848400"):
        with pytest.raises(ValidationError):
            SlotRequest(party_size=4, starts_at=value)


def test_slots_in_restaurant_time():
    validate_slot(SATURDAY.astimezone(UTC), BEFORE)
    validate_slot(SATURDAY + timedelta(hours=9), BEFORE)
    validate_slot(SATURDAY + timedelta(days=3, hours=1), BEFORE)
    for invalid in (
        SATURDAY - timedelta(minutes=90), SATURDAY + timedelta(seconds=1),
        SATURDAY + timedelta(minutes=30), SATURDAY + timedelta(hours=10, minutes=30),
        SATURDAY + timedelta(days=1, hours=9), SATURDAY + timedelta(days=2, hours=1),
    ):
        with pytest.raises(ValueError):
            validate_slot(invalid, BEFORE)
    with pytest.raises(ValueError):
        validate_slot(SATURDAY, SATURDAY)


@pytest.mark.parametrize("payload", [{}, {"confirm": False}, {"confirm": 1}, {"confirm": "true"}])
def test_human_action_requires_literal_true(payload):
    with pytest.raises(ValidationError):
        ReservationAction.model_validate(payload)


@pytest.mark.asyncio
async def test_reservation_tool_permissions():
    args = {"party_size": 4, "starts_at": SATURDAY.isoformat()}
    for name in ("confirm_reservation", "cancel_reservation"):
        assert name not in TOOLS and name not in TABLETALK_TOOLS
        with pytest.raises(ToolError):
            await dispatch(name, "{}", TABLETALK_TOOLS)
    for name in ("check_availability", "prepare_reservation", "get_reservation"):
        assert name in TABLETALK_TOOLS
        assert "conversation_id" not in TOOLS[name].definition().parameters["properties"]
    with pytest.raises(ToolError):
        await dispatch("prepare_reservation", json.dumps(args), TABLETALK_TOOLS)
    with pytest.raises(ToolError):
        await dispatch("prepare_reservation", json.dumps(args), frozenset(), object())
    with pytest.raises(ToolError):
        await dispatch("prepare_reservation", json.dumps(dict(args, conversation_id=str(uuid4()))),
                       TABLETALK_TOOLS, object())

@pytest.mark.asyncio
async def test_december_26_calendar_tool():
    facts = await dispatch("get_restaurant_hours", '{"local_date":"2026-12-26"}', TABLETALK_TOOLS)
    assert facts["weekday"] == "saturday"
    assert facts["scheduled_starts"] == ["11:00", "12:30", "14:00", "15:30", "17:00", "18:30", "20:00"]
    start = datetime(2026, 12, 26, 11, tzinfo=LOCAL_ZONE)
    validate_slot(start, start - timedelta(days=1))
