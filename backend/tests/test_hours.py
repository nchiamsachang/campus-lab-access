from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.hours import lab_weekday_minute

MONDAY, TUESDAY, WEDNESDAY, SUNDAY = 0, 1, 2, 6


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


@pytest.mark.parametrize(
    "moment, expected",
    [
        # winter, chicago is utc-6
        (utc(2027, 1, 6, 14, 0), (WEDNESDAY, 8 * 60)),
        # midnight and the change of day happen in chicago time, not utc
        (utc(2027, 1, 6, 5, 59), (TUESDAY, 23 * 60 + 59)),
        (utc(2027, 1, 6, 6, 0), (WEDNESDAY, 0)),
        # summer, chicago is utc-5
        (utc(2027, 7, 5, 13, 0), (MONDAY, 8 * 60)),
    ],
    ids=["winter-opening", "last-minute-of-tuesday", "midnight-wednesday", "summer-opening"],
)
def test_converts_to_chicago_weekday_and_minute(moment, expected):
    assert lab_weekday_minute(moment) == expected


def test_spring_forward_skips_two_to_three_local():
    # 2027-03-14 at 02:00 local the clock jumps to 03:00
    before = lab_weekday_minute(utc(2027, 3, 14, 7, 59))
    after = lab_weekday_minute(utc(2027, 3, 14, 8, 0))
    assert before == (SUNDAY, 1 * 60 + 59)
    assert after == (SUNDAY, 3 * 60)
    # no instant that day maps to a minute from 02:00 to 02:59
    minutes = {lab_weekday_minute(utc(2027, 3, 14, 0, 0) + timedelta(minutes=m))[1] for m in range(24 * 60)}
    assert not minutes & set(range(120, 180))


def test_fall_back_repeats_one_to_two_local():
    # 2027-11-07 at 02:00 local the clock goes back to 01:00, so 01:30 happens twice
    first = lab_weekday_minute(utc(2027, 11, 7, 6, 30))
    second = lab_weekday_minute(utc(2027, 11, 7, 7, 30))
    assert first == second == (SUNDAY, 90)


def test_other_offsets_give_the_same_answer_for_the_same_instant():
    instant = utc(2027, 1, 6, 14, 0)
    assert lab_weekday_minute(instant.astimezone(timezone(timedelta(hours=9)))) == lab_weekday_minute(instant)


def test_a_time_without_a_zone_is_refused():
    with pytest.raises(ValueError, match="time zone"):
        lab_weekday_minute(datetime(2027, 1, 6, 14, 0))
