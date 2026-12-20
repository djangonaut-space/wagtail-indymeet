"""Tests for mapping calendar busy intervals onto the recurring weekly grid."""

from datetime import datetime
from datetime import timezone as dt_timezone

import time_machine

from availability.calendar_week import (
    current_week_window,
    intervals_to_slots,
    utc_slots_to_timezone,
    week_start_sunday,
)
from tests.timezones import QUARTER_HOUR_TIMEZONE, US_EASTERN_TIMEZONE

UTC = dt_timezone.utc


def test_week_start_sunday_on_sunday():
    sunday_noon = datetime(2026, 7, 5, 12, 0, tzinfo=UTC)
    assert week_start_sunday(sunday_noon) == datetime(2026, 7, 5, tzinfo=UTC)


def test_week_start_sunday_midweek():
    wednesday = datetime(2026, 7, 8, 23, 59, tzinfo=UTC)
    assert week_start_sunday(wednesday) == datetime(2026, 7, 5, tzinfo=UTC)


@time_machine.travel("2026-07-08 12:00:00", tick=False)  # a Wednesday
def test_current_week_window():
    window_start, window_end, week_start = current_week_window()
    assert week_start == datetime(2026, 7, 5, tzinfo=UTC)  # Sunday
    assert window_start == datetime(2026, 7, 8, tzinfo=UTC)  # today 00:00
    assert window_end == datetime(2026, 7, 12, tzinfo=UTC)  # next Sunday


def test_intervals_to_slots_maps_busy_to_recurring_slots():
    week_start = datetime(2026, 7, 5, tzinfo=UTC)  # Sunday
    window_start = datetime(2026, 7, 8, tzinfo=UTC)  # Wednesday (day 3)
    # Busy Wed 14:00-15:00 UTC -> day 3 -> 72 + 14 = 86.0, plus 86.5
    intervals = [
        (
            datetime(2026, 7, 8, 14, 0, tzinfo=UTC),
            datetime(2026, 7, 8, 15, 0, tzinfo=UTC),
        )
    ]
    assert intervals_to_slots(intervals, week_start, window_start) == {86.0, 86.5}


def test_intervals_before_window_start_are_ignored():
    week_start = datetime(2026, 7, 5, tzinfo=UTC)
    window_start = datetime(2026, 7, 8, tzinfo=UTC)  # today = Wednesday
    # Monday event is earlier in the week than "today" -> not imported.
    intervals = [
        (
            datetime(2026, 7, 6, 9, 0, tzinfo=UTC),
            datetime(2026, 7, 6, 10, 0, tzinfo=UTC),
        )
    ]
    assert intervals_to_slots(intervals, week_start, window_start) == set()


@time_machine.travel("2026-07-08 12:00:00", tick=False)  # EDT, UTC-4
def test_utc_slots_to_timezone_shifts_to_wall_clock():
    # Wed 14:00 UTC -> Wed 10:00 New York; Sun 00:00 UTC wraps to Sat 20:00.
    assert utc_slots_to_timezone({86.0, 0.0}, US_EASTERN_TIMEZONE) == {82.0, 164.0}


def test_utc_slots_to_timezone_utc_is_unchanged():
    assert utc_slots_to_timezone({86.0, 86.5}, "UTC") == {86.0, 86.5}


def test_utc_slots_to_timezone_marks_both_straddled_cells():
    # Sun 00:00-00:30 UTC is Sun 05:45-06:15 in Kathmandu (UTC+5:45), which
    # overlaps both the 05:30 and 06:00 cells.
    assert utc_slots_to_timezone({0.0}, QUARTER_HOUR_TIMEZONE) == {5.5, 6.0}


def test_partial_slot_overlap_marks_touched_slots():
    week_start = datetime(2026, 7, 5, tzinfo=UTC)
    window_start = datetime(2026, 7, 5, tzinfo=UTC)
    # Sunday 00:10-00:40 touches the 00:00 and 00:30 slots (0.0 and 0.5).
    intervals = [
        (
            datetime(2026, 7, 5, 0, 10, tzinfo=UTC),
            datetime(2026, 7, 5, 0, 40, tzinfo=UTC),
        )
    ]
    assert intervals_to_slots(intervals, week_start, window_start) == {0.0, 0.5}
