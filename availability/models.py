from django.conf import settings
from django.db import models
from django.urls import reverse

from availability.fields import EncryptedTextField
from availability.managers import (
    CalendarBusyPeriodManager,
    CalendarConnectionManager,
)
from availability.providers import google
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


class CalendarConnection(models.Model):
    """
    A user's connection to a Google Calendar account used to derive busy times.

    A user can connect more than one Google account; each connection is
    identified by its ``account_label`` (the Google email). OAuth tokens are
    encrypted at rest.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="calendar_connections",
    )

    # Human-readable identity of the connected account (e.g. Google email),
    # shown in the UI so users can tell which account is linked.
    account_label = models.CharField(max_length=254, blank=True, default="")

    # --- OAuth credentials (Google) ---
    refresh_token = EncryptedTextField(blank=True, default="")
    scopes = models.TextField(
        blank=True, default="", help_text="Space-separated scopes the user granted."
    )

    # --- Sync metadata ---
    # ``last_synced_at`` is the last *successful* sync; the rest add observability.
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_sync_attempted_at = models.DateTimeField(null=True, blank=True)
    # How far into the future the cached busy periods currently reach.
    synced_until = models.DateTimeField(null=True, blank=True)
    # Empty string means the connection is healthy.
    last_sync_error = models.TextField(blank=True, default="")

    # --- Google push-notification (webhook) channel ---
    # ``webhook_channel_id`` is our generated UUID, ``webhook_resource_id`` is
    # Google's opaque id, and ``webhook_channel_token`` is a shared secret.
    webhook_channel_id = models.CharField(
        max_length=64, blank=True, default="", db_index=True
    )
    webhook_resource_id = models.CharField(max_length=255, blank=True, default="")
    webhook_channel_token = EncryptedTextField(blank=True, default="")
    webhook_expires_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = CalendarConnectionManager()

    class Meta:
        verbose_name = "Calendar Connection"
        verbose_name_plural = "Calendar Connections"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "account_label"],
                name="unique_user_calendar_account",
            )
        ]

    def __str__(self) -> str:
        label = self.account_label or "Google Calendar"
        return f"{self.user}'s {label} connection"

    @property
    def has_live_updates(self) -> bool:
        """Whether the user let Google notify us when their calendar changes."""
        return google.EVENTS_SCOPE in self.scopes.split()

    @property
    def is_fully_set_up(self) -> bool:
        """Whether we can read the user's busy times.

        Google lets people decline individual permissions and still connect.
        """
        return bool(self.refresh_token) and google.FREEBUSY_SCOPE in self.scopes.split()


class CalendarBusyPeriod(models.Model):
    """A concrete busy interval cached from a connected calendar."""

    connection = models.ForeignKey(
        CalendarConnection,
        on_delete=models.CASCADE,
        related_name="busy_periods",
    )
    start = models.DateTimeField()
    end = models.DateTimeField()

    objects = CalendarBusyPeriodManager()

    class Meta:
        verbose_name = "Calendar Busy Period"
        verbose_name_plural = "Calendar Busy Periods"
        ordering = ["start"]
        indexes = [
            models.Index(fields=["connection", "start"]),
            models.Index(fields=["connection", "end"]),
        ]

    def __str__(self) -> str:
        return f"{self.connection} busy {self.start:%Y-%m-%d %H:%M} - {self.end:%H:%M}"
