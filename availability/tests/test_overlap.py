"""Tests for availability calculation utilities."""

from django.test import TestCase
import time_machine

from accounts.factories import UserFactory
from availability.factories import UserAvailabilityFactory
from availability.overlap import (
    AvailabilityWindow,
    calculate_overlap,
    calculate_user_overlap,
    count_one_hour_block_values,
    count_one_hour_blocks,
    find_best_one_hour_windows,
    get_user_slot_values,
    get_user_slots,
)
from availability.slots import Slot
from tests.timezones import (
    CENTRAL_EUROPEAN_TIMEZONE,
    US_EASTERN_TIMEZONE,
)


def utc_slots(*values: float) -> list[Slot]:
    """Build UTC slots for the given weekly slot values."""
    return [Slot("UTC", value) for value in values]


class AvailabilityUtilsTestCase(TestCase):
    """Test availability calculation utilities."""

    def setUp(self):
        """Create test users with availability."""
        self.user1 = UserFactory(username="user1", email="user1@example.com")
        self.user2 = UserFactory(username="user2", email="user2@example.com")
        self.user3 = UserFactory(username="user3", email="user3@example.com")

        # User1: Monday 10:00-15:00 UTC (10 slots = 5 hours)
        # Slots: 34.0, 34.5, 35.0, 35.5, 36.0, 36.5, 37.0, 37.5, 38.0, 38.5
        self.avail1 = UserAvailabilityFactory(
            user=self.user1, slots=[34.0 + (i * 0.5) for i in range(10)]
        )

        # User2: Monday 12:00-16:00 UTC (8 slots = 4 hours)
        # Slots: 36.0, 36.5, 37.0, 37.5, 38.0, 38.5, 39.0, 39.5
        self.avail2 = UserAvailabilityFactory(
            user=self.user2, slots=[36.0 + (i * 0.5) for i in range(8)]
        )

        # User3: No availability
        # (no UserAvailability object created)

    def test_count_one_hour_blocks(self):
        """Test counting 1-hour blocks from slots."""
        # Two consecutive slots = 1 hour block
        self.assertEqual(count_one_hour_blocks(utc_slots(10.0, 10.5)), 1)

        # Four consecutive slots = 2 hour blocks
        self.assertEqual(count_one_hour_blocks(utc_slots(10.0, 10.5, 11.0, 11.5)), 2)

        # Non-consecutive slots
        self.assertEqual(count_one_hour_blocks(utc_slots(10.0, 10.5, 12.0, 12.5)), 2)

        # Single slot
        self.assertEqual(count_one_hour_blocks(utc_slots(10.0)), 0)

        # Empty slots
        self.assertEqual(count_one_hour_blocks([]), 0)

        # Gap before a consecutive pair
        self.assertEqual(count_one_hour_blocks(utc_slots(10.0, 11.0, 11.5)), 1)

    def test_count_one_hour_block_values(self):
        """Blocks are counted from unordered values without overlapping."""
        self.assertEqual(count_one_hour_block_values([11.0, 10.0, 10.5]), 1)
        self.assertEqual(count_one_hour_block_values(frozenset()), 0)

    @time_machine.travel("2024-06-17", tick=False)
    def test_slot_values_match_overlap(self):
        """
        Intersected slot values agree with calculate_overlap across timezones.

        Team allocation uses the float values for speed, so its overlap checks
        must match the Slot-based overlap organizers see on availability pages.
        """
        eastern = UserFactory(username="eastern")
        UserAvailabilityFactory(
            user=eastern,
            slots=[33.0 + (i * 0.5) for i in range(12)],  # Mon 13:00-19:00 UTC
            slots_timezone=US_EASTERN_TIMEZONE,
        )
        berlin = UserFactory(username="berlin")
        UserAvailabilityFactory(
            user=berlin,
            slots=[38.0 + (i * 0.5) for i in range(12)],  # Mon 12:00-18:00 UTC
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )
        users = [self.user1, eastern, berlin]

        overlap, hours = calculate_overlap(users)
        slot_values = frozenset.intersection(
            *(get_user_slot_values(user) for user in users)
        )

        self.assertEqual(hours, 2)
        self.assertEqual(slot_values, {slot.slot_utc for slot in overlap})
        self.assertEqual(count_one_hour_block_values(slot_values), hours)

    @time_machine.travel("2024-06-17", tick=False)
    def test_get_user_slots_preserves_utc_default_users(self):
        """UTC-default availability remains directly comparable."""
        self.assertEqual(
            [slot.slot_utc for slot in get_user_slots(self.user1)],
            self.avail1.slots,
        )

    @time_machine.travel("2024-06-17", tick=False)
    def test_get_user_slots_converts_mixed_timezone_users(self):
        """Local wall-clock slots in user timezones derive matching UTC slots."""
        ny_user = UserFactory(username="ny_user", email="ny@example.com")
        berlin_user = UserFactory(username="berlin_user", email="berlin@example.com")
        UserAvailabilityFactory(
            user=ny_user,
            slots=[33.0],  # Monday 9:00 America/New_York -> Monday 13:00 UTC
            slots_timezone=US_EASTERN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=berlin_user,
            slots=[39.0],  # Monday 15:00 Europe/Berlin -> Monday 13:00 UTC
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )

        self.assertEqual([slot.slot_utc for slot in get_user_slots(ny_user)], [37.0])
        self.assertEqual(
            [slot.slot_utc for slot in get_user_slots(berlin_user)], [37.0]
        )
        # The two users' slots are the same instant, so they compare equal.
        self.assertEqual(get_user_slots(ny_user), get_user_slots(berlin_user))

    def test_calculate_overlap(self):
        """Test overlap calculation for groups and pairs."""
        # User1 and User2 overlap on Monday 12:00-15:00 (6 slots = 3 hours)
        # Expected overlap: 36.0, 36.5, 37.0, 37.5, 38.0, 38.5
        slots, hours = calculate_overlap([self.user1, self.user2])
        self.assertEqual(hours, 3)
        self.assertEqual(len(slots), 6)

        # Single user (returns their full availability)
        slots, hours = calculate_overlap([self.user1])
        self.assertEqual(hours, 5)

        # User with no availability
        slots, hours = calculate_overlap([self.user3])
        self.assertEqual(hours, 0)
        self.assertEqual(slots, [])

        # Mixed: user with and without availability
        slots, hours = calculate_overlap([self.user1, self.user3])
        self.assertEqual(hours, 0)  # No overlap because user3 has no availability

        # No users
        self.assertEqual(calculate_overlap([]), ([], 0))

    def test_calculate_overlap_uses_user_timezones(self):
        """Mixed-timezone users overlap by derived UTC slots."""
        ny_user = UserFactory(username="ny_overlap", email="ny-overlap@example.com")
        berlin_user = UserFactory(
            username="berlin_overlap", email="berlin-overlap@example.com"
        )
        UserAvailabilityFactory(
            user=ny_user,
            slots=[33.0, 33.5],
            slots_timezone=US_EASTERN_TIMEZONE,
        )
        UserAvailabilityFactory(
            user=berlin_user,
            slots=[39.0, 39.5],
            slots_timezone=CENTRAL_EUROPEAN_TIMEZONE,
        )

        with time_machine.travel("2024-06-17", tick=False):
            slots, hours = calculate_overlap([ny_user, berlin_user])

        self.assertEqual([slot.slot_utc for slot in slots], [37.0, 37.5])
        self.assertEqual(hours, 1)

    def test_calculate_user_overlap(self):
        """Test the two-user convenience wrapper around calculate_overlap."""
        slots = calculate_user_overlap(self.user1, self.user2)
        self.assertEqual(len(slots), 6)

    def test_find_best_one_hour_windows(self):
        """Test ranking one-hour windows by how many users are available."""
        windows = find_best_one_hour_windows([self.user1, self.user2], top_n=2)
        self.assertEqual(len(windows), 2)
        self.assertTrue(all(window.total_available == 2 for window in windows))
        self.assertIn("Mon", windows[0].formatted_time)

    def test_availability_window_properties(self):
        """Test the AvailabilityWindow dataclass' derived properties."""
        window = AvailabilityWindow(
            slot_range=tuple(utc_slots(34.0, 34.5)),  # Monday 10:00-11:00
            formatted_time="Mon 10:00 AM - 11:00 AM",
            available_users=[self.user1, self.user2],
            unavailable_users=[self.user3],
            role_counts={"Captain": 1, "Navigator": 0},
        )

        self.assertEqual(window.total_available, 2)
        self.assertEqual(window.role_summary, "Captain: 1")
        self.assertEqual(window.unavailable_member_ids, [self.user3.id])
        self.assertEqual(window.start_datetime.weekday(), 0)  # Monday
