"""High-level calendar busy-time helpers used by views and background tasks."""

import logging
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from availability.models import CalendarBusyPeriod, CalendarConnection
from availability.providers import google
from availability.providers.base import CalendarProvider, CalendarSyncError
from availability.calendar_week import current_week_window, intervals_to_slots

logger = logging.getLogger(__name__)

# How far ahead to cache busy periods.
SYNC_HORIZON = timedelta(days=30)
# Busy periods ending more than this far in the past are pruned.
RETENTION = timedelta(days=7)
# A connection is stale (eligible for refresh) once its last sync is older than this.
SYNC_STALE_AFTER = timedelta(hours=6)


def get_provider(connection: CalendarConnection) -> CalendarProvider:
    """Instantiate the provider implementation for a connection."""
    return google.GoogleCalendarProvider(connection)


def sync_connection(connection: CalendarConnection) -> None:
    """Refresh a connection's cached busy periods from the provider.

    Fetches the next :data:`SYNC_HORIZON` of busy intervals, replaces the stored
    future periods, prunes old ones, and records sync metadata. Raises
    :class:`CalendarSyncError` if the busy-time fetch fails (existing periods are
    left untouched in that case).
    """
    now = timezone.now()
    window_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    window_end = now + SYNC_HORIZON
    provider = get_provider(connection)

    connection.last_sync_attempted_at = now
    try:
        intervals = provider.get_busy_intervals(window_start, window_end)
    except CalendarSyncError as exc:
        connection.last_sync_error = str(exc)
        connection.save(
            update_fields=["last_sync_attempted_at", "last_sync_error", "updated_at"]
        )
        raise

    with transaction.atomic():
        connection.busy_periods.ending_after(window_start).delete()
        CalendarBusyPeriod.objects.bulk_create(
            [
                CalendarBusyPeriod(connection=connection, start=start, end=end)
                for start, end in intervals
            ]
        )
        connection.busy_periods.ending_before(now - RETENTION).delete()

    connection.last_synced_at = now
    connection.synced_until = window_end
    connection.last_sync_error = ""
    connection.save(
        update_fields=[
            "last_synced_at",
            "last_sync_attempted_at",
            "synced_until",
            "last_sync_error",
            "updated_at",
        ]
    )


def connection_busy_slots(connection: CalendarConnection) -> set[float]:
    """Busy recurring-week slots for a single connection (current week, from today)."""
    window_start, window_end, week_start = current_week_window()
    periods = connection.busy_periods.overlapping(window_start, window_end)
    intervals = [(period.start, period.end) for period in periods]
    return intervals_to_slots(intervals, week_start, window_start)


def users_busy_slots(users) -> dict[int, set[float]]:
    """Union of cached busy slots across all connections, for many users in one query."""
    window_start, window_end, week_start = current_week_window()
    busy_by_user: dict[int, set[float]] = {user.id: set() for user in users}

    intervals_by_user: dict[int, list[tuple[datetime, datetime]]] = {}
    periods = (
        CalendarBusyPeriod.objects.for_users(users)
        .overlapping(window_start, window_end)
        .values_list("connection__user_id", "start", "end")
    )
    for user_id, start, end in periods:
        intervals_by_user.setdefault(user_id, []).append((start, end))

    for user_id, intervals in intervals_by_user.items():
        busy_by_user[user_id] = intervals_to_slots(intervals, week_start, window_start)

    return busy_by_user


def prune_busy_periods() -> int:
    """Delete cached busy periods ending more than :data:`RETENTION` ago."""
    deleted, _ = CalendarBusyPeriod.objects.ending_before(
        timezone.now() - RETENTION
    ).delete()
    return deleted
