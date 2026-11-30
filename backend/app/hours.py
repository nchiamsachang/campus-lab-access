from datetime import datetime
from zoneinfo import ZoneInfo

# lab hours on chain are in this zone, with daylight saving from the tz database
LAB_TIMEZONE = ZoneInfo("America/Chicago")


def lab_weekday_minute(moment: datetime) -> tuple[int, int]:
    """weekday (0 monday) and minute of the day in lab time for an exact instant."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        # a naive time could be read in any zone, so it is never guessed
        raise ValueError("the time must carry a time zone")
    local = moment.astimezone(LAB_TIMEZONE)
    return local.weekday(), local.hour * 60 + local.minute
