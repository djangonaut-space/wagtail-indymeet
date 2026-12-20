"""Unit tests for the availability QuerySet/manager methods.

These exercise the ORM-layer filters directly (rather than through the service
functions that call them) so the "overlapping" and "ending before/after" rules
are pinned down at the database boundary.
"""

from datetime import datetime
from datetime import timezone as dt_timezone

import pytest

from availability.factories import CalendarConnectionFactory
from availability.models import CalendarBusyPeriod

UTC = dt_timezone.utc


def _period(connection, start, end):
    return CalendarBusyPeriod.objects.create(
        connection=connection, start=start, end=end
    )


# --------------------------------------------------------------------------- #
# CalendarBusyPeriodQuerySet.overlapping
# --------------------------------------------------------------------------- #
@pytest.mark.django_db
def test_overlapping_returns_only_touching_periods():
    conn = CalendarConnectionFactory.create()
    window_start = datetime(2026, 7, 8, tzinfo=UTC)
    window_end = datetime(2026, 7, 12, tzinfo=UTC)

    inside = _period(
        conn, datetime(2026, 7, 9, 10, tzinfo=UTC), datetime(2026, 7, 9, 11, tzinfo=UTC)
    )
    straddle_start = _period(
        conn, datetime(2026, 7, 7, 23, tzinfo=UTC), datetime(2026, 7, 8, 1, tzinfo=UTC)
    )
    straddle_end = _period(
        conn,
        datetime(2026, 7, 11, 23, tzinfo=UTC),
        datetime(2026, 7, 12, 1, tzinfo=UTC),
    )
    # Excluded: fully before, fully after, and the two that merely abut the edges.
    _period(
        conn, datetime(2026, 7, 5, 10, tzinfo=UTC), datetime(2026, 7, 5, 11, tzinfo=UTC)
    )
    _period(
        conn,
        datetime(2026, 7, 12, 10, tzinfo=UTC),
        datetime(2026, 7, 12, 11, tzinfo=UTC),
    )
    _period(  # ends exactly at window_start
        conn, datetime(2026, 7, 7, 23, tzinfo=UTC), window_start
    )
    _period(  # starts exactly at window_end
        conn, window_end, datetime(2026, 7, 12, 1, tzinfo=UTC)
    )

    result = set(
        CalendarBusyPeriod.objects.overlapping(window_start, window_end).values_list(
            "pk", flat=True
        )
    )
    assert result == {inside.pk, straddle_start.pk, straddle_end.pk}


@pytest.mark.django_db
def test_overlapping_is_available_on_the_related_manager():
    """The service layer calls ``connection.busy_periods.overlapping(...)``."""
    conn = CalendarConnectionFactory.create()
    window_start = datetime(2026, 7, 8, tzinfo=UTC)
    window_end = datetime(2026, 7, 12, tzinfo=UTC)
    inside = _period(
        conn, datetime(2026, 7, 9, 10, tzinfo=UTC), datetime(2026, 7, 9, 11, tzinfo=UTC)
    )
    _period(
        conn, datetime(2026, 7, 5, 10, tzinfo=UTC), datetime(2026, 7, 5, 11, tzinfo=UTC)
    )

    result = list(conn.busy_periods.overlapping(window_start, window_end))
    assert result == [inside]


# --------------------------------------------------------------------------- #
# CalendarBusyPeriodQuerySet.ending_after / ending_before
# --------------------------------------------------------------------------- #
@pytest.mark.django_db
def test_ending_after_and_before_split_on_end_time():
    conn = CalendarConnectionFactory.create()
    moment = datetime(2026, 7, 8, 12, tzinfo=UTC)
    ends_earlier = _period(
        conn, datetime(2026, 7, 8, 9, tzinfo=UTC), datetime(2026, 7, 8, 10, tzinfo=UTC)
    )
    ends_later = _period(
        conn, datetime(2026, 7, 8, 13, tzinfo=UTC), datetime(2026, 7, 8, 14, tzinfo=UTC)
    )
    # A period ending exactly at ``moment`` is in neither set (both are strict).
    ends_at_moment = _period(conn, datetime(2026, 7, 8, 11, tzinfo=UTC), moment)

    after = set(
        CalendarBusyPeriod.objects.ending_after(moment).values_list("pk", flat=True)
    )
    before = set(
        CalendarBusyPeriod.objects.ending_before(moment).values_list("pk", flat=True)
    )
    assert after == {ends_later.pk}
    assert before == {ends_earlier.pk}
    assert ends_at_moment.pk not in after
    assert ends_at_moment.pk not in before
