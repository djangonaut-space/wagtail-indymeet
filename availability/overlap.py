"""
Utility functions for calculating availability overlaps between users.

These are generic slot helpers over UserAvailability. Team-formation specific
overlap logic (which depends on home.models) lives in home.team_availability
instead. Display formatting lives in availability.formatting, and slot
conversion is the Slot class's job (see availability.slots).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from availability.models import UserAvailability
from availability.slots import (
    FLOAT_COMPARISON_THRESHOLD,
    HOURS_PER_WEEK,
    SLOT_INCREMENT,
    Slot,
)

if TYPE_CHECKING:
    from accounts.models import CustomUser


@dataclass
class AvailabilityWindow:
    """
    Represents a time window with user availability information.

    Attributes:
        slot_range: Tuple of (start_slot, end_slot) representing the time window
        formatted_time: Human-readable time string (e.g., "Mon 2:00 PM - 3:00 PM")
        available_users: List of users available during this window
        unavailable_users: List of users not available during this window
        role_counts: Optional dict mapping role names to counts
    """

    slot_range: tuple[Slot, Slot]
    formatted_time: str
    available_users: list["CustomUser"]
    unavailable_users: list["CustomUser"]
    role_counts: dict[str, int] = field(default_factory=dict)

    @property
    def total_available(self) -> int:
        """Total count of available users."""
        return len(self.available_users)

    @property
    def role_summary(self) -> str:
        """Format role counts as a comma-separated string."""
        role_parts = [
            f"{role}: {count}" for role, count in self.role_counts.items() if count > 0
        ]
        return ", ".join(role_parts)

    @property
    def unavailable_member_ids(self) -> list[int]:
        return [user.id for user in self.unavailable_users]

    @property
    def start_datetime(self) -> datetime:
        """
        Return a datetime object representing the start of this window.

        Returns:
            UTC datetime for the start of this availability window
        """
        return self.slot_range[0].utc


def get_user_slots(user: "CustomUser") -> list[Slot]:
    """
    Get availability slots for a user, in the user's own timezone.

    Args:
        user: A CustomUser instance

    Returns:
        Slots tagged with the user's ``slots_timezone``. Empty if the user has
        no availability set.
    """
    try:
        availability = user.availability
    except UserAvailability.DoesNotExist:
        return []

    return availability.get_slots()


def get_user_slot_values(user: "CustomUser") -> frozenset[float]:
    """
    Get a user's availability as comparable UTC weekly slot values.

    ``Slot`` equality and hashing go through Python-level methods, which is
    slow when availability is intersected many times, as team allocation does.
    ``slot_utc`` is exactly what ``Slot`` compares on, so sets of these floats
    intersect the same way sets of slots do.

    Args:
        user: A CustomUser instance

    Returns:
        The user's UTC slot values. Empty if the user has no availability set.
    """
    return frozenset(slot.slot_utc for slot in get_user_slots(user))


def count_one_hour_block_values(slot_values: Iterable[float]) -> int:
    """
    Count the number of 1-hour blocks in a collection of UTC slot values.

    A 1-hour block consists of two consecutive 30-minute slots. Blocks don't
    overlap, so three consecutive slots make a single block.

    Args:
        slot_values: UTC weekly slot values, in any order

    Returns:
        Number of complete 1-hour blocks
    """
    ordered = sorted(slot_values)
    hour_blocks = 0
    i = 0

    while i < len(ordered) - 1:
        # Compare with a tolerance because non-hour-aligned timezones produce
        # quarter-hour float remainders.
        delta = ordered[i + 1] - ordered[i]
        if abs(delta - SLOT_INCREMENT) < FLOAT_COMPARISON_THRESHOLD:
            hour_blocks += 1
            i += 2  # Skip both slots that form this hour block
        else:
            i += 1  # Move to next slot

    return hour_blocks


def count_one_hour_blocks(slots: list[Slot]) -> int:
    """
    Count the number of 1-hour blocks from a list of 30-minute slots.

    A 1-hour block consists of two consecutive 30-minute slots.

    Args:
        slots: Slots to count, in any order

    Returns:
        Number of complete 1-hour blocks
    """
    return count_one_hour_block_values(slot.slot_utc for slot in slots)


def calculate_overlap(
    users: list["CustomUser"],
) -> tuple[list[Slot], int]:
    """
    Find slots where ALL users are available simultaneously.

    Each user's stored slots are local wall-clock weekly slots in their own
    ``slots_timezone``. Slots compare by instant, so intersecting the users'
    slot sets matches people across timezones without any manual conversion.
    """
    if not users:
        return [], 0

    all_user_slots = [set(get_user_slots(user)) for user in users]

    overlapping_slots = set.intersection(*all_user_slots)
    sorted_overlap = sorted(overlapping_slots)

    hour_blocks = count_one_hour_blocks(sorted_overlap)

    return sorted_overlap, hour_blocks


def calculate_user_overlap(
    user1: "CustomUser",
    user2: "CustomUser",
) -> list[Slot]:
    """
    Calculate overlapping slots between two individual users.

    Args:
        user1: First CustomUser instance
        user2: Second CustomUser instance

    Returns:
        Chronologically sorted slots where both users are available
    """
    slots, _ = calculate_overlap([user1, user2])
    return slots


def find_best_one_hour_windows(
    users: list["CustomUser"],
    top_n: int = 5,
) -> list[AvailabilityWindow]:
    """
    Find top N one-hour UTC windows with most user availability.

    Analyzes all possible 1-hour windows (335 total across a week) and returns
    the windows with the most users available, ranked by availability.

    Args:
        users: List of CustomUser instances to analyze
        top_n: Number of top windows to return (default 5)

    Returns:
        List of AvailabilityWindow instances sorted by availability (descending)
    """
    windows = []
    total_possible_windows = int(HOURS_PER_WEEK / SLOT_INCREMENT) - 1
    user_slots_by_id = {user.id: set(get_user_slots(user)) for user in users}

    for i in range(total_possible_windows):
        start_slot = Slot("UTC", i * SLOT_INCREMENT)
        end_slot = start_slot + SLOT_INCREMENT

        available_users = []
        unavailable_users = []

        for user in users:
            user_slots = user_slots_by_id[user.id]

            if start_slot in user_slots and end_slot in user_slots:
                available_users.append(user)
            else:
                unavailable_users.append(user)

        if len(available_users) > 1:
            window_end = end_slot + SLOT_INCREMENT
            formatted_time = (
                f"{start_slot.format_local} - {window_end.format_time_only}"
            )

            windows.append(
                AvailabilityWindow(
                    slot_range=(start_slot, end_slot),
                    formatted_time=formatted_time,
                    available_users=available_users,
                    unavailable_users=unavailable_users,
                )
            )

    sorted_windows = sorted(
        windows,
        key=lambda x: x.total_available,
        reverse=True,
    )

    return sorted_windows[:top_n]
