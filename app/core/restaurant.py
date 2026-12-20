from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

LOCAL_ZONE = ZoneInfo("Asia/Kolkata")
SLOT = timedelta(minutes=90)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SCHEDULE = (None, (12, 21), (12, 21), (12, 21), (12, 22), (11, 22), (11, 20))
HOURS = {
    day: f"{hours[0]}:00–{hours[1]}:00" if hours else "Closed"
    for day, hours in zip(WEEKDAYS, SCHEDULE)
}


def schedule_for(day: date) -> dict:
    weekday = WEEKDAYS[day.weekday()]
    hours = SCHEDULE[day.weekday()]
    starts = [] if hours is None else [
        f"{minute // 60:02}:{minute % 60:02}"
        for minute in range(hours[0] * 60, hours[1] * 60 - 89, 90)
    ]
    return {"date": day.isoformat(), "weekday": weekday, "timezone": LOCAL_ZONE.key,
            "hours": {weekday: HOURS[weekday]}, "scheduled_starts": starts}


def validate_slot(starts_at: datetime, now: datetime) -> None:
    local = starts_at.astimezone(LOCAL_ZONE)
    hours = SCHEDULE[local.weekday()]
    if starts_at <= now:
        raise ValueError("Choose a future reservation time")
    if hours is None:
        raise ValueError("The restaurant is closed on Mondays")
    opening = local.replace(hour=hours[0], minute=0, second=0, microsecond=0)
    closing = opening.replace(hour=hours[1])
    if local < opening or local + SLOT > closing or (local - opening) % SLOT:
        raise ValueError(
            f"Choose a 90-minute slot starting at {opening:%H:%M} or a multiple of "
            f"90 minutes later, ending by {closing:%H:%M} Asia/Kolkata"
        )
