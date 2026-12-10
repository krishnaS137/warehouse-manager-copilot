ISSUE_TEXT = {
    "STAFF_INACTIVE": "The selected staff member is inactive.",
    "STAFF_SKILL_MISSING": (
        "The selected staff member lacks the required skill."
    ),
    "STAFF_NOT_ROSTERED": (
        "The selected staff member is not rostered for the due time."
    ),
    "STAFF_ROSTER_AMBIGUOUS": (
        "The selected staff member has conflicting roster entries."
    ),
    "STAFF_ON_LEAVE": "The selected staff member is on leave.",
    "DUE_TIME_NOT_FUTURE": "The due time must be in the future.",
    "COMBINED_DESTINATION_CAPACITY_EXCEEDED": (
        "The combined requested quantity exceeds remaining capacity."
    ),
    "REQUEST_SKU_MISMATCH": (
        "A selected batch does not belong to the requested SKU."
    ),
        "BATCH_NONPERISHABLE_EXPIRY_CONFLICT": (
        "The non-perishable batch has an unexpected expiry date; "
        "its normal-use eligibility cannot be confirmed."
    ),
}


def describe_issue(code: str) -> str:
    """
    Return a safe explanation.

    Unmapped codes remain visible rather than being silently discarded.
    """
    return ISSUE_TEXT.get(
        code,
        f"Additional validation issue: {code}",
    )