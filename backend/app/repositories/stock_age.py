import sqlite3
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class StockAgeRecord:
    bin_id: str
    batch_id: str
    sku_id: str
    sku_name: str
    quantity: int
    is_perishable: bool
    received_on: date | None
    expires_on: date | None
    quality_state: str


def get_wh01_stock_age_records(
    connection: sqlite3.Connection,
    *,
    sku_id: str | None = None,
    bin_id: str | None = None,
) -> list[StockAgeRecord]:
    """
    Read positive batch balances in WH-01.

    This query deliberately excludes WH-02. It does not classify bins
    as picking, reserve, staging or hold because our current schema
    does not yet contain those categories.
    """
    rows = connection.execute(
        """
        SELECT
            sb.bin_id,
            sb.batch_id,
            sb.sku_id,
            sb.quantity,
            s.name AS sku_name,
            s.is_perishable,
            b.received_on,
            b.expires_on,
            b.quality_state
        FROM stock_balances AS sb
        JOIN bins AS bin
            ON bin.bin_id = sb.bin_id
        JOIN skus AS s
            ON s.sku_id = sb.sku_id
        JOIN batches AS b
            ON b.batch_id = sb.batch_id
           AND b.sku_id = sb.sku_id
        WHERE bin.warehouse_id = 'WH-01'
          AND sb.quantity > 0
          AND (? IS NULL OR sb.sku_id = ?)
          AND (? IS NULL OR sb.bin_id = ?)
        ORDER BY sb.sku_id, sb.batch_id, sb.bin_id
        """,
        (sku_id, sku_id, bin_id, bin_id),
    ).fetchall()

    return [
        StockAgeRecord(
            bin_id=row["bin_id"],
            batch_id=row["batch_id"],
            sku_id=row["sku_id"],
            sku_name=row["sku_name"],
            quantity=row["quantity"],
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
        for row in rows
    ]