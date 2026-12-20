"""Tests for availability slot formatting utilities."""

from django.test import TestCase
import time_machine

from availability.formatting import (
    format_availability_by_day,
    format_slots_as_ranges,
)
from availability.slots import Slot
from tests.timezones import US_EASTERN_TIMEZONE


def utc_slots(*values: float) -> list[Slot]:
    """Build UTC slots for the given weekly slot values."""
    return [Slot("UTC", value) for value in values]


class FormattingTestCase(TestCase):
    """Test slot formatting utilities."""

    def test_format_slots_as_ranges(self):
        """Test formatting slots as time ranges."""
        # Consecutive slots
        ranges = format_slots_as_ranges(utc_slots(10.0, 10.5, 11.0, 11.5))
        self.assertEqual(len(ranges), 1)
        self.assertIn("Sun", ranges[0])

        # Non-consecutive slots
        ranges = format_slots_as_ranges(utc_slots(10.0, 10.5, 12.0, 12.5))
        self.assertEqual(len(ranges), 2)

        # Empty slots
        self.assertEqual(format_slots_as_ranges([]), [])

    @time_machine.travel("2024-06-17", tick=False)
    def test_format_slots_as_ranges_in_timezone(self):
        """UTC slots are displayed in the requested timezone."""
        ranges = format_slots_as_ranges(utc_slots(37.0, 37.5), US_EASTERN_TIMEZONE)
        self.assertEqual(ranges, ["Mon 9:00 AM - 10:00 AM"])

    def test_format_availability_by_day(self):
        """Test grouping slots by day with formatted ranges."""
        result = format_availability_by_day(utc_slots(8.0, 8.5, 34.0))
        self.assertEqual(
            result,
            {
                "Sun": ["8:00 AM - 9:00 AM"],
                "Mon": ["10:00 AM - 10:30 AM"],
            },
        )

        self.assertEqual(format_availability_by_day([]), {})

    @time_machine.travel("2024-06-17", tick=False)
    def test_format_availability_by_day_in_timezone(self):
        """Slots crossing midnight in the viewer's timezone move to the prior day."""
        # Monday 02:00 UTC is Sunday 22:00 in New York during DST.
        result = format_availability_by_day(utc_slots(26.0), US_EASTERN_TIMEZONE)
        self.assertEqual(result, {"Sun": ["10:00 PM - 10:30 PM"]})
