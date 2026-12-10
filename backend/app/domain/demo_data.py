from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class DemoBatch:
    batch_id: str
    received_on: date
    expires_on: date | None
    quantity: int


def build_demo_batches(business_date: date) -> tuple[DemoBatch, ...]:
    """
    Build a small fictional set of batches for development.

    This is not the full assignment dataset.
    """
    received_on = business_date - timedelta(days=5)

    return (
        DemoBatch(
            batch_id="DEMO-BATCH-EXPIRED",
            received_on=received_on,
            expires_on=business_date - timedelta(days=1),
            quantity=10,
        ),
        DemoBatch(
            batch_id="DEMO-BATCH-TODAY",
            received_on=received_on,
            expires_on=business_date,
            quantity=20,
        ),
        DemoBatch(
            batch_id="DEMO-BATCH-UNKNOWN",
            received_on=received_on,
            expires_on=None,
            quantity=15,
        ),
    )