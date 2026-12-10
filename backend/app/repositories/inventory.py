import sqlite3
from dataclasses import dataclass
from datetime import date

from app.domain.batches import Batch, BatchEligibility, assess_batch
from app.utils.errors import RecordNotFoundError


@dataclass(frozen=True)
class InventorySnapshot:
    bin_id: str
    batch_id: str
    sku_id: str
    physical_quantity: int
    active_picked_quantity: int
    eligibility: BatchEligibility


@dataclass(frozen=True)
class LedgerDifference:
    bin_id: str
    batch_id: str
    balance_quantity: int
    ledger_quantity: int
    difference: int


def get_inventory_snapshot(
    connection: sqlite3.Connection,
    *,
    bin_id: str,
    batch_id: str,
    business_date: date,
) -> InventorySnapshot:
    """
    Read one batch/bin balance and assess its batch.

    This is not an available-to-promise calculation. Other movement
    commitments are not yet represented by the current schema.
    """
    row = connection.execute(
        """
        SELECT
            sb.bin_id,
            sb.batch_id,
            sb.sku_id,
            sb.quantity,
            s.is_perishable,
            b.received_on,
            b.expires_on,
            b.quality_state,
            COALESCE(
                (
                    SELECT SUM(pc.quantity)
                    FROM pick_commitments AS pc
                    WHERE pc.source_bin_id = sb.bin_id
                      AND pc.batch_id = sb.batch_id
                      AND pc.status = 'ACTIVE'
                ),
                0
            ) AS active_picked_quantity
        FROM stock_balances AS sb
        JOIN skus AS s
            ON s.sku_id = sb.sku_id
        JOIN batches AS b
            ON b.batch_id = sb.batch_id
           AND b.sku_id = sb.sku_id
        WHERE sb.bin_id = ?
          AND sb.batch_id = ?
        """,
        (bin_id, batch_id),
    ).fetchone()

    if row is None:
        raise RecordNotFoundError(
            "The requested batch/bin balance was not found.",
            details={"bin_id": bin_id, "batch_id": batch_id},
        )

    batch = Batch(
        batch_id=row["batch_id"],
        sku_id=row["sku_id"],
        is_perishable=bool(row["is_perishable"]),
        received_on=(
            date.fromisoformat(row["received_on"])
            if row["received_on"] is not None
            else None
        ),
        expires_on=(
            date.fromisoformat(row["expires_on"])
            if row["expires_on"] is not None
            else None
        ),
        quality_state=row["quality_state"],
    )

    return InventorySnapshot(
        bin_id=row["bin_id"],
        batch_id=row["batch_id"],
        sku_id=row["sku_id"],
        physical_quantity=row["quantity"],
        active_picked_quantity=row["active_picked_quantity"],
        eligibility=assess_batch(batch, business_date),
    )


def find_ledger_differences(
    connection: sqlite3.Connection,
) -> list[LedgerDifference]:
    """
    Compare current balances with the sum of recorded ledger movements.

    Returns mismatches only. A missing balance or missing ledger history
    is treated as zero for this comparison.
    """
    rows = connection.execute(
        """
        WITH balance_keys AS (
            SELECT bin_id, batch_id
            FROM stock_balances

            UNION

            SELECT bin_id, batch_id
            FROM inventory_movements
        ),
        ledger_totals AS (
            SELECT
                bin_id,
                batch_id,
                SUM(quantity_delta) AS ledger_quantity
            FROM inventory_movements
            GROUP BY bin_id, batch_id
        )
        SELECT
            k.bin_id,
            k.batch_id,
            COALESCE(sb.quantity, 0) AS balance_quantity,
            COALESCE(lt.ledger_quantity, 0) AS ledger_quantity
        FROM balance_keys AS k
        LEFT JOIN stock_balances AS sb
            ON sb.bin_id = k.bin_id
           AND sb.batch_id = k.batch_id
        LEFT JOIN ledger_totals AS lt
            ON lt.bin_id = k.bin_id
           AND lt.batch_id = k.batch_id
        WHERE COALESCE(sb.quantity, 0)
            != COALESCE(lt.ledger_quantity, 0)
        ORDER BY k.bin_id, k.batch_id
        """
    ).fetchall()

    return [
        LedgerDifference(
            bin_id=row["bin_id"],
            batch_id=row["batch_id"],
            balance_quantity=row["balance_quantity"],
            ledger_quantity=row["ledger_quantity"],
            difference=(
                row["balance_quantity"] - row["ledger_quantity"]
            ),
        )
        for row in rows
    ]