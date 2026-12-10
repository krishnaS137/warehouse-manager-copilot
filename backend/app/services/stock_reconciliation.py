import sqlite3
from dataclasses import dataclass

from app.repositories.inventory import (
    LedgerDifference,
    find_ledger_differences,
)


@dataclass(frozen=True)
class ReconciliationResult:
    consistent: bool
    differences: tuple[LedgerDifference, ...]


def reconcile_stock(
    connection: sqlite3.Connection,
) -> ReconciliationResult:
    """
    Compare current stock balances with recorded ledger totals.

    This is read-only. A consistent result does not prove the full
    warehouse workflow is correct.
    """
    differences = tuple(find_ledger_differences(connection))

    return ReconciliationResult(
        consistent=not differences,
        differences=differences,
    )