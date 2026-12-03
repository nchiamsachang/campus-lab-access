from datetime import datetime
from zoneinfo import ZoneInfo

# lab hours on chain are in this zone, with daylight saving from the tz database
LAB_TIMEZONE = ZoneInfo("America/Chicago")


def lab_local_time(moment: datetime) -> datetime:
    """an exact instant shown in lab time."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        # a naive time could be read in any zone, so it is never guessed
        raise ValueError("the time must carry a time zone")
    return moment.astimezone(LAB_TIMEZONE)


def lab_weekday_minute(moment: datetime) -> tuple[int, int]:
    """weekday (0 monday) and minute of the day in lab time for an exact instant."""
    local = lab_local_time(moment)
    return local.weekday(), local.hour * 60 + local.minute
