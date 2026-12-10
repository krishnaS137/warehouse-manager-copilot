from datetime import datetime, timezone

from app.domain.dock_schedule import DockBooking, find_dock_conflicts


def time(hour: int) -> datetime:
    return datetime(2026, 3, 1, hour, tzinfo=timezone.utc)


def test_overlapping_active_booking_is_returned() -> None:
    bookings = [
        DockBooking("BOOK-01", "DOCK-01", time(9), time(11), True),
    ]

    conflicts = find_dock_conflicts(
        dock_id="DOCK-01",
        start_at=time(10),
        end_at=time(12),
        bookings=bookings,
    )

    assert [booking.booking_id for booking in conflicts] == ["BOOK-01"]


def test_touching_intervals_do_not_overlap() -> None:
    bookings = [
        DockBooking("BOOK-01", "DOCK-01", time(9), time(10), True),
    ]

    conflicts = find_dock_conflicts(
        dock_id="DOCK-01",
        start_at=time(10),
        end_at=time(11),
        bookings=bookings,
    )

    assert conflicts == []


def test_update_can_exclude_its_own_booking() -> None:
    bookings = [
        DockBooking("BOOK-01", "DOCK-01", time(9), time(11), True),
    ]

    conflicts = find_dock_conflicts(
        dock_id="DOCK-01",
        start_at=time(10),
        end_at=time(12),
        bookings=bookings,
        exclude_booking_id="BOOK-01",
    )

    assert conflicts == []