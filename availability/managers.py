"""QuerySets and managers for the availability app.

The busy-period filters (overlapping, prunable) live here as chainable QuerySet
methods so the rules are defined once and testable directly against the
database.
"""

from __future__ import annotations

from datetime import datetime

from django.db import models


class CalendarBusyPeriodQuerySet(models.QuerySet):
    """Queries over cached busy intervals (``CalendarBusyPeriod``)."""

    def overlapping(self, start: datetime, end: datetime) -> CalendarBusyPeriodQuerySet:
        """Periods overlapping the half-open window ``[start, end)`` (abutting excluded)."""
        return self.filter(start__lt=end, end__gt=start)

    def ending_after(self, moment: datetime) -> CalendarBusyPeriodQuerySet:
        """Periods that end strictly after ``moment`` (the future-facing rows)."""
        return self.filter(end__gt=moment)

    def ending_before(self, moment: datetime) -> CalendarBusyPeriodQuerySet:
        """Periods that end strictly before ``moment`` (prunable stale rows)."""
        return self.filter(end__lt=moment)


CalendarBusyPeriodManager = models.Manager.from_queryset(CalendarBusyPeriodQuerySet)
