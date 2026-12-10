from contextlib import closing
from datetime import datetime, timezone

import pytest

from app.db.connection import connect_database
from app.services.staff_scheduling import assess_named_staff
from app.utils.errors import RecordNotFoundError


def test_unknown_named_staff_is_not_replaced(
    replenishment_environment,
) -> None:
    with closing(
        connect_database(replenishment_environment)
    ) as connection:
        with pytest.raises(RecordNotFoundError):
            assess_named_staff(
                connection,
                staff_id="MISSING",
                required_skill="REPLENISHMENT",
                due_at_utc=datetime(
                    2026, 3, 10, 10, tzinfo=timezone.utc
                ),
            )