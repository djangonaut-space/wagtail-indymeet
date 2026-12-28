from django.conf import settings
from django.db import models
from django.urls import reverse

from availability.slots import Slot


class UserAvailability(models.Model):
    """
    Stores a user's general weekly availability as local wall-clock slots.

    Each availability slot is stored as a number representing hours from
    the start of the week (Sunday 00:00) in ``slots_timezone``:
    - Range: 0.0 to 167.5 (7 days * 24 hours, in 0.5 hour increments)
    - Format: hours as float

    Examples:
        - Sunday 00:00 local = 0.0
        - Monday 00:00 local = 24.0
        - Monday 14:30 local = 38.5 (24 + 14.5)
        - Saturday 23:30 local = 167.5 (6*24 + 23.5)

    Existing rows default to UTC so previously stored UTC slots retain their
    meaning until users explicitly save local-time availability.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="availability",
    )
    slots = models.JSONField(default=list, blank=True)
    slots_timezone = models.CharField(max_length=64, default="UTC")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User Availability"
        verbose_name_plural = "User Availabilities"

    def __str__(self) -> str:
        return f"{self.user}'s availability"

    def add_slot(self, day: int, hour: float) -> None:
        """
        Add a local wall-clock time slot to availability.

        Args:
            day: Day of week (0=Sunday, 6=Saturday)
            hour: Hour in slots_timezone (0.0-23.5 in 0.5 increments)
        """
        slot_value = (day * 24.0) + hour
        if slot_value not in self.slots:
            self.slots.append(slot_value)
            self.slots.sort()

    def remove_slot(self, day: int, hour: float) -> None:
        """
        Remove a local wall-clock time slot from availability.

        Args:
            day: Day of week (0=Sunday, 6=Saturday)
            hour: Hour in slots_timezone (0.0-23.5 in 0.5 increments)
        """
        slot_value = (day * 24.0) + hour
        if slot_value in self.slots:
            self.slots.remove(slot_value)

    def clear_slots(self) -> None:
        """Clear all availability slots."""
        self.slots = []

    def get_slots(self) -> list[Slot]:
        """
        Get availability as :class:`~availability.slots.Slot` objects.

        Each returned slot carries this row's ``slots_timezone``, so callers can
        render or compare it without separately tracking which timezone the raw
        float came from.
        """
        return [Slot(self.slots_timezone, float(slot)) for slot in self.slots]

    def get_slots_for_day(self, day: int) -> list[float]:
        """
        Get all time slots for a specific day.

        Args:
            day: Day of week (0=Sunday, 6=Saturday)

        Returns:
            List of hours (0.0-23.5) available on that day
        """
        day_start = day * 24.0
        day_end = day_start + 24.0
        day_slots = []
        for slot in self.slots:
            if day_start <= slot < day_end:
                day_slots.append(slot - day_start)
        return day_slots

    def get_absolute_url(self) -> str:
        return reverse("availability")

    def get_full_url(self) -> str:
        return settings.BASE_URL + self.get_absolute_url()
