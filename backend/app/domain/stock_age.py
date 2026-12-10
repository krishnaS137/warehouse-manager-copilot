from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class StockAgeFacts:
    received_on: date | None
    expires_on: date | None
    is_perishable: bool
    quality_state: str


@dataclass(frozen=True)
class StockAgeAssessment:
    age_days: int | None
    days_until_expiry: int | None
    expired: bool | None
    flags: tuple[str, ...]


def assess_stock_age(
    facts: StockAgeFacts,
    *,
    business_date: date,
) -> StockAgeAssessment:
    """
    Assess age and expiry using one supplied business date.

    Expiry is valid throughout the expiry date. A batch is expired
    when its expiry date is before the business date.
    """
    if facts.quality_state not in {"UNASSESSED", "PASS", "FAIL"}:
        raise ValueError("Unknown quality state.")

    flags: list[str] = []
    age_days: int | None = None
    days_until_expiry: int | None = None

    if facts.received_on is None:
        flags.append("RECEIPT_DATE_UNKNOWN")
    elif facts.received_on > business_date:
        # Do not display a negative age as if it were a valid age.
        flags.append("RECEIPT_DATE_IN_FUTURE")
    else:
        age_days = (business_date - facts.received_on).days
        if age_days > 60:
            flags.append("AGEING")

    if (
        not facts.is_perishable
        and facts.expires_on is not None
    ):
        # Keep the source date visible in the insight, but do not
        # interpret inconsistent data as a normal expiry assessment.
        flags.append("NONPERISHABLE_EXPIRY_CONFLICT")
        expired = None

    elif facts.expires_on is None:
        if facts.is_perishable:
            flags.append("PERISHABLE_EXPIRY_UNKNOWN")

        expired = None

    else:
        days_until_expiry = (
            facts.expires_on - business_date
        ).days

        expired = facts.expires_on < business_date

        if expired:
            flags.append("EXPIRED")

        elif (
            facts.is_perishable
            and days_until_expiry <= 30
        ):
            flags.append("NEAR_EXPIRY")

    return StockAgeAssessment(
        age_days=age_days,
        days_until_expiry=days_until_expiry,
        expired=expired,
        flags=tuple(flags),
    )