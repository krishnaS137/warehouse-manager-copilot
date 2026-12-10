from dataclasses import dataclass
from datetime import datetime
from typing import Sequence


@dataclass(frozen=True)
class DockBooking:
    booking_id: str
    dock_id: str
    start_at: datetime
    end_at: datetime
    active: bool


def _validate_interval(start_at: datetime, end_at: datetime) -> None:
    for value in (start_at, end_at):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Dock times must be timezone-aware.")

    if start_at >= end_at:
        raise ValueError("Dock start must be before dock end.")


def find_dock_conflicts(
    *,
    dock_id: str,
    start_at: datetime,
    end_at: datetime,
    bookings: Sequence[DockBooking],
    exclude_booking_id: str | None = None,
) -> list[DockBooking]:
    """
    Find active bookings overlapping a proposed interval.

    exclude_booking_id supports checking an update without treating the
    booking being edited as a conflict with itself.
    """
    if not dock_id.strip():
        raise ValueError("Dock ID cannot be empty.")

    _validate_interval(start_at, end_at)

    conflicts: list[DockBooking] = []

    for booking in bookings:
        _validate_interval(booking.start_at, booking.end_at)

        if not booking.active:
            continue

        if booking.dock_id != dock_id:
            continue

        if booking.booking_id == exclude_booking_id:
            continue

        if start_at < booking.end_at and booking.start_at < end_at:
            conflicts.append(booking)

    return sorted(
        conflicts,
        key=lambda booking: (booking.start_at, booking.booking_id),
    )