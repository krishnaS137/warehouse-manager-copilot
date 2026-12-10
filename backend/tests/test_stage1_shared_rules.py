from contextlib import closing
from datetime import date, datetime, timezone

import pytest

from app.core.clock import RequestClock
from app.db.connection import (
    connect_database,
    write_transaction,
)
from app.domain.batches import Batch, assess_batch
from app.domain.business_period import (
    business_period,
    trailing_business_dates,
)
from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)
from app.domain.stock_age import (
    StockAgeFacts,
    assess_stock_age,
)
from app.services.cycle_counts import (
    build_count_discrepancy_insight,
)
from app.services.replenishment_assessment import (
    assess_replenishment_request,
)
from app.services.stock_age import (
    build_stock_age_insight,
)


TODAY = date(2026, 3, 11)


@pytest.mark.parametrize(
    "expires",
    [
        date(2026, 3, 1),
        date(2026, 3, 11),
        date(2026, 4, 1),
    ],
)
def test_inconsistent_nonperishable_expiry_fails_closed(
    expires,
):
    batch = Batch(
        batch_id="B",
        sku_id="S",
        is_perishable=False,
        received_on=date(2026, 1, 1),
        expires_on=expires,
        quality_state="PASS",
    )

    eligibility = assess_batch(
        batch,
        TODAY,
    )

    age = assess_stock_age(
        StockAgeFacts(
            received_on=batch.received_on,
            expires_on=expires,
            is_perishable=False,
            quality_state="PASS",
        ),
        business_date=TODAY,
    )

    assert not eligibility.eligible
    assert eligibility.reasons == (
        "NONPERISHABLE_EXPIRY_CONFLICT",
    )

    assert age.expired is None
    assert age.days_until_expiry is None
    assert "NONPERISHABLE_EXPIRY_CONFLICT" in age.flags
    assert "EXPIRED" not in age.flags
    assert "NEAR_EXPIRY" not in age.flags


def test_expiry_conflict_is_visible_in_insight(
    daily_insight_environment,
):
    _, path = daily_insight_environment

    with write_transaction(path) as connection:
        connection.execute(
            """
            UPDATE batches
            SET expires_on = '2026-01-01'
            WHERE batch_id = 'BATCH-01'
            """
        )

    clock = RequestClock.capture(
        datetime(
            2026,
            3,
            11,
            6,
            tzinfo=timezone.utc,
        )
    )

    with closing(connect_database(path)) as connection:
        result = build_stock_age_insight(
            connection,
            clock=clock,
        )

    assert result["items"][0]["expires_on"] == "2026-01-01"
    assert result["items"][0]["expired"] is None

    assert any(
        item["issue"] == "NONPERISHABLE_EXPIRY_CONFLICT"
        for item in result["missing"]
    )


def test_business_period_uses_14_local_dates_and_as_of():
    period = trailing_business_dates(
        TODAY,
        14,
    )

    assert period.start_date == date(2026, 2, 26)

    assert period.start_utc == datetime(
        2026,
        2,
        25,
        18,
        30,
        tzinfo=timezone.utc,
    )

    assert period.end_exclusive_utc == datetime(
        2026,
        3,
        11,
        18,
        30,
        tzinfo=timezone.utc,
    )

    now = datetime(
        2026,
        3,
        11,
        6,
        tzinfo=timezone.utc,
    )

    assert period.contains(
        period.start_utc,
        as_of_utc=now,
    )

    assert not period.contains(
        datetime(
            2026,
            2,
            25,
            18,
            29,
            59,
            tzinfo=timezone.utc,
        ),
        as_of_utc=now,
    )

    assert not period.contains(
        datetime(
            2026,
            3,
            11,
            6,
            0,
            1,
            tzinfo=timezone.utc,
        ),
        as_of_utc=now,
    )

    assert not period.contains(
        period.end_exclusive_utc,
        as_of_utc=period.end_exclusive_utc,
    )


def test_period_rejects_bad_inputs():
    with pytest.raises(ValueError):
        trailing_business_dates(TODAY, 0)

    with pytest.raises(ValueError):
        trailing_business_dates(TODAY, True)

    with pytest.raises(ValueError):
        business_period(
            TODAY,
            date(2026, 3, 10),
        )

    with pytest.raises(ValueError):
        business_period(
            TODAY,
            TODAY,
        ).contains(
            datetime(2026, 3, 11),
            as_of_utc=datetime.now(timezone.utc),
        )


def test_counts_accept_offset_timestamp_at_kolkata_start(
    daily_insight_environment,
):
    _, path = daily_insight_environment

    clock = RequestClock.capture(
        datetime(
            2026,
            3,
            11,
            6,
            tzinfo=timezone.utc,
        )
    )

    with write_transaction(path) as connection:
        connection.execute(
            """
            UPDATE cycle_counts
            SET completed_at_utc =
                '2026-02-26T00:00:00+05:30'
            WHERE count_id = 'COUNT-01'
            """
        )

    with closing(connect_database(path)) as connection:
        result = build_count_discrepancy_insight(
            connection,
            clock=clock,
        )

    assert result["items"][0]["count_id"] == "COUNT-01"


@pytest.mark.parametrize(
    ("skill", "eligible"),
    [
        ("FORKLIFT", True),
        ("REPLENISHMENT", False),
    ],
)
def test_replenishment_uses_documented_forklift_skill(
    replenishment_environment,
    skill,
    eligible,
):
    path = replenishment_environment

    with write_transaction(path) as connection:
        connection.execute(
            """
            INSERT INTO staff (
                staff_id,
                full_name
            )
            VALUES ('P1', 'Test Person')
            """
        )

        connection.execute(
            """
            INSERT INTO staff_skills (
                staff_id,
                skill_code
            )
            VALUES ('P1', ?)
            """,
            (skill,),
        )

        connection.execute(
            """
            INSERT INTO staff_roster (
                roster_id,
                staff_id,
                business_date,
                shift_name,
                start_at_utc,
                end_at_utc
            )
            VALUES (
                'R1',
                'P1',
                '2026-03-10',
                'MORNING',
                '2026-03-10T00:30:00Z',
                '2026-03-10T08:30:00Z'
            )
            """
        )

    request = ReplenishmentAssessmentInput.model_validate(
        {
            "sku_id": "SKU-01",
            "destination_bin_id": "PICK-01",
            "staff_id": "P1",
            "due_at": "2026-03-10T07:00:00Z",
            "lines": [
                {
                    "source_bin_id": "RESERVE-01",
                    "batch_id": "BATCH-01",
                    "quantity": 10,
                }
            ],
        }
    )

    clock = RequestClock.capture(
        datetime(
            2026,
            3,
            10,
            6,
            tzinfo=timezone.utc,
        )
    )

    with closing(connect_database(path)) as connection:
        connection.execute("BEGIN")

        result = assess_replenishment_request(
            connection,
            request=request,
            clock=clock,
        )

    assert (
        result["staff"]["eligible_for_checked_rules"]
        is eligible
    )