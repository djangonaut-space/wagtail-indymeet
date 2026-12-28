"""
Formatting helpers for displaying availability slots as human-readable times.

Groups slots into display ranges in a viewer's timezone. Per-slot conversion
and formatting is the Slot class's job (see availability.slots); overlap calculation
lives in availability.overlap.
"""

from availability.slots import SLOT_INCREMENT, Slot


def _group_consecutive_slots(sorted_slots: list[Slot]) -> list[tuple[Slot, Slot]]:
    """
    Group consecutive time slots into ranges.

    Args:
        sorted_slots: Slots sorted chronologically

    Returns:
        List of (range_start, range_end) tuples representing consecutive slot ranges
    """
    if not sorted_slots:
        return []

    ranges = []
    range_start = sorted_slots[0]
    range_end = sorted_slots[0]

    for slot in sorted_slots[1:]:
        if range_end.is_adjacent_to(slot):
            range_end = slot
        else:
            ranges.append((range_start, range_end))
            range_start = slot
            range_end = slot

    ranges.append((range_start, range_end))

    return ranges


def format_slots_as_ranges(
    slots: list[Slot],
    timezone_name: str = "UTC",
) -> list[str]:
    """
    Format slots as time ranges for display.

    Groups consecutive viewer-local slots into ranges like
    "Mon 2:00 PM - 3:30 PM".

    Args:
        slots: Slots to format
        timezone_name: IANA timezone name for display conversion

    Returns:
        List of formatted time range strings
    """
    if not slots:
        return []

    # Re-express in the viewer's timezone so day names and wrap-around read
    # correctly, then group. Slots stay equal to their UTC originals.
    local_slots = sorted(slot.in_tz(timezone_name) for slot in slots)

    formatted_ranges = []
    for range_start, range_end in _group_consecutive_slots(local_slots):
        # Add SLOT_INCREMENT to get the end time (end of the last 30-min slot).
        end_slot = range_end + SLOT_INCREMENT
        formatted_ranges.append(
            f"{range_start.format_local} - {end_slot.format_time_only}"
        )

    return formatted_ranges


def format_availability_by_day(
    slots: list[Slot],
    timezone_name: str = "UTC",
) -> dict[str, list[str]]:
    """
    Format slots grouped by display-local day.

    Args:
        slots: Slots to format
        timezone_name: IANA timezone name for display conversion

    Returns:
        Dict mapping day names to lists of time ranges
        Example: {"Sun": ["7:30 AM - 10:00 AM"], "Mon": ["9:00 AM - 5:00 PM"]}
    """
    if not slots:
        return {}

    local_slots = sorted(slot.in_tz(timezone_name) for slot in slots)

    day_slots: dict[str, list[Slot]] = {day: [] for day in Slot.DAY_NAMES}
    for slot in local_slots:
        if 0 <= slot.day_index < 7:
            day_slots[slot.day_name].append(slot)

    day_ranges = {}
    for day_name, day_slot_list in day_slots.items():
        if not day_slot_list:
            continue

        ranges = []
        for range_start, range_end in _group_consecutive_slots(day_slot_list):
            end_slot = range_end + SLOT_INCREMENT
            ranges.append(
                f"{range_start.format_time_only} - {end_slot.format_time_only}"
            )

        day_ranges[day_name] = ranges

    return day_ranges
