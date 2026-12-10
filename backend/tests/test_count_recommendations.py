from contextlib import closing
from datetime import datetime, timezone

import pytest

from app.core.clock import RequestClock
from app.db.connection import connect_database, write_transaction
from app.services.cycle_counts import build_count_discrepancy_insight


CLOCK = RequestClock.capture(
    datetime(2026, 3, 11, 6, tzinfo=timezone.utc)
)


def insight(path):
    with closing(connect_database(path)) as connection:
        return build_count_discrepancy_insight(
            connection,
            clock=CLOCK,
        )


@pytest.mark.parametrize(
    ("expected", "counted", "recommendation"),
    [
        (100, 90, "CONSIDER_RECOUNT"),
        (100, 110, "CONSIDER_RECOUNT"),
        (100, 91, "CONSIDER_ADJUSTMENT"),
        (0, 1, "REVIEW_ZERO_EXPECTED"),
    ],
)
def test_recommendation_threshold_and_zero(
    daily_insight_environment,
    expected,
    counted,
    recommendation,
):
    _, path = daily_insight_environment

    with write_transaction(path) as connection:
        connection.execute(
            """
            UPDATE cycle_counts
            SET expected_quantity = ?,
                counted_quantity = ?
            WHERE count_id = 'COUNT-01'
            """,
            (expected, counted),
        )

    result = insight(path)

    assert result["items"][0]["recommendation"] == recommendation
    assert "not been checked" in result["recommendation_limitations"][1]


def test_empty_counts_suggest_count_but_disclose_unknown_coverage(
    daily_insight_environment,
):
    _, path = daily_insight_environment

    with write_transaction(path) as connection:
        connection.execute("DELETE FROM cycle_counts")

    result = insight(path)

    assert result["items"] == []
    assert "consider requesting a count" in result["suggestions"][0]
    assert "unverified" in result["suggestions"][0]


def test_matching_count_is_not_mistaken_for_no_counts(
    daily_insight_environment,
):
    _, path = daily_insight_environment

    with write_transaction(path) as connection:
        connection.execute(
            """
            UPDATE cycle_counts
            SET counted_quantity = expected_quantity
            """
        )

    result = insight(path)

    assert result["items"] == []
    assert result["suggestions"] == []