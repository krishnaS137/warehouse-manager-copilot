import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import pytest

from app.core.clock import RequestClock
from app.db.connection import (
    connect_database,
    write_transaction,
)
from app.services.inbound import build_inbound_insight
from app.tools.contracts import InsightToolRequest
from app.tools.runner import run_insight_tool


# 10:00 on 11 March in Kolkata.
CLOCK = RequestClock.capture(
    datetime(
        2026,
        3,
        11,
        4,
        30,
        tzinfo=timezone.utc,
    )
)


@pytest.fixture
def inbound_environment(api_environment):
    client, path = api_environment

    with write_transaction(path) as connection:
        connection.executemany(
            """
            INSERT INTO warehouses (
                warehouse_id,
                name
            )
            VALUES (?, ?)
            """,
            [
                ("WH-01", "Main"),
                ("WH-02", "Other"),
            ],
        )

        connection.execute(
            """
            INSERT INTO contacts (
                contact_id,
                kind,
                name
            )
            VALUES (
                'SUP-01',
                'SUPPLIER',
                'Supplier'
            )
            """
        )

        connection.execute(
            """
            INSERT INTO purchase_orders (
                po_id,
                supplier_id,
                created_date
            )
            VALUES (
                'PO-01',
                'SUP-01',
                '2026-03-01'
            )
            """
        )

        rows = [
            (
                "D-OVER",
                "WH-01",
                "2026-03-11T02:30:00Z",
                "SCHEDULED",
            ),
            (
                "D-DUE",
                "WH-01",
                "2026-03-11T09:30:00Z",
                "EXPECTED",
            ),
            (
                "D-WAIT",
                "WH-01",
                "2026-03-11T03:00:00Z",
                "ARRIVED",
            ),
            (
                "D-OLD",
                "WH-01",
                "2026-03-10T10:00:00+05:30",
                "PARTIAL",
            ),
            (
                "D-NONE",
                "WH-01",
                None,
                "EXPECTED",
            ),
            (
                "D-DONE",
                "WH-01",
                "2026-03-11T00:00:00Z",
                "RECEIVED",
            ),
            (
                "D-OTHER",
                "WH-02",
                "2026-03-11T00:00:00Z",
                "EXPECTED",
            ),
        ]

        connection.executemany(
            """
            INSERT INTO deliveries (
                delivery_id,
                warehouse_id,
                po_id,
                expected_at_utc,
                status
            )
            VALUES (?, ?, 'PO-01', ?, ?)
            """,
            rows,
        )

        connection.execute(
            """
            INSERT INTO docks (
                dock_id,
                warehouse_id,
                direction
            )
            VALUES (
                'DOCK-1',
                'WH-01',
                'INBOUND'
            )
            """
        )

        connection.execute(
            """
            INSERT INTO dock_appointments (
                appointment_id,
                delivery_id,
                dock_id,
                start_at_utc,
                end_at_utc,
                status,
                created_at_utc
            )
            VALUES (
                'APT-1',
                'D-OVER',
                'DOCK-1',
                '2026-03-11T02:30:00Z',
                '2026-03-11T03:30:00Z',
                'BOOKED',
                '2026-03-10T02:00:00Z'
            )
            """
        )

    return client, path


def test_due_overdue_unknown_and_appointment(
    inbound_environment,
):
    _, path = inbound_environment

    result = run_insight_tool(
        path,
        request=InsightToolRequest(
            capability="INS-01"
        ),
        clock=CLOCK,
    )

    assert result["metrics"] == {
        "due_today_count": 3,
        "overdue_count": 3,
    }

    assert [
        item["delivery_id"]
        for item in result["overdue"]
    ] == [
        "D-OLD",
        "D-OVER",
        "D-WAIT",
    ]

    by_id = {
        item["delivery_id"]: item
        for item in result["overdue"]
    }

    assert by_id["D-OVER"]["hours_late"] == 2
    assert (
        by_id["D-OVER"]["overdue_class"]
        == "NOT_ARRIVED"
    )
    assert by_id["D-OVER"]["appointment_id"] == "APT-1"

    assert (
        by_id["D-WAIT"]["overdue_class"]
        == "ARRIVED_WAITING"
    )

    assert by_id["D-OLD"]["overdue_class"] == "PARTIAL"

    assert (
        result["unknown_expected_time"][0]["delivery_id"]
        == "D-NONE"
    )

    assert result["status"] == "missing_data"


def test_no_open_deliveries_is_empty(
    inbound_environment,
):
    _, path = inbound_environment

    with write_transaction(path) as connection:
        connection.execute(
            """
            UPDATE deliveries
            SET status = 'CANCELLED'
            WHERE warehouse_id = 'WH-01'
            """
        )

    with closing(connect_database(path)) as connection:
        result = build_inbound_insight(
            connection,
            clock=CLOCK,
        )

    assert result["status"] == "empty"
    assert result["metrics"]["overdue_count"] == 0


def test_invalid_expected_time_is_never_invented(
    inbound_environment,
):
    _, path = inbound_environment

    with write_transaction(path) as connection:
        connection.execute(
            """
            UPDATE deliveries
            SET expected_at_utc = 'not-a-date'
            WHERE delivery_id = 'D-DUE'
            """
        )

    result = run_insight_tool(
        path,
        request=InsightToolRequest(
            capability="INS-01"
        ),
        clock=CLOCK,
    )

    assert any(
        item["issue"] == "EXPECTED_TIME_INVALID"
        for item in result["missing"]
    )

    assert any(
        item["delivery_id"] == "D-DUE"
        for item in result["unknown_expected_time"]
    )


def test_api_endpoint_returns_inbound(
    inbound_environment,
):
    client, _ = inbound_environment

    response = client.get(
        "/api/insights/inbound"
    )

    assert response.status_code == 200
    assert response.json()["data"]["capability"] == "INS-01"


def test_appointment_clash_and_update_guard(
    inbound_environment,
):
    _, path = inbound_environment

    # This overlaps the existing 02:30–03:30 booking.
    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(path) as connection:
            connection.execute(
                """
                INSERT INTO dock_appointments
                VALUES (
                    'APT-2',
                    'D-DUE',
                    'DOCK-1',
                    '2026-03-11T03:00:00Z',
                    '2026-03-11T04:00:00Z',
                    'BOOKED',
                    '2026-03-10T02:00:00Z'
                )
                """
            )

    # This one does not overlap.
    with write_transaction(path) as connection:
        connection.execute(
            """
            INSERT INTO dock_appointments
            VALUES (
                'APT-2',
                'D-DUE',
                'DOCK-1',
                '2026-03-11T04:00:00Z',
                '2026-03-11T05:00:00Z',
                'BOOKED',
                '2026-03-10T02:00:00Z'
            )
            """
        )

    # Updating it into a clash is also blocked.
    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(path) as connection:
            connection.execute(
                """
                UPDATE dock_appointments
                SET start_at_utc = '2026-03-11T03:00:00Z'
                WHERE appointment_id = 'APT-2'
                """
            )