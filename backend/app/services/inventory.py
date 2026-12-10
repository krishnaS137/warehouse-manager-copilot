import sqlite3
from datetime import datetime


def record_inventory_movement(
    connection: sqlite3.Connection,
    *,
    movement_id: str,
    bin_id: str,
    batch_id: str,
    sku_id: str,
    quantity_delta: int,
    movement_type: str,
    occurred_at: str,
    reference_type: str,
    reference_id: str,
) -> None:
    """
    Update one stock balance and append its matching ledger entry.

    This is an internal database primitive. The caller must:
    - already be inside a write transaction;
    - enforce approval and action-specific warehouse rules;
    - group all related movements and business updates in that transaction.

    This function does not commit the caller's transaction.
    """
    if not connection.in_transaction:
        raise RuntimeError(
            "Inventory movements require an active transaction."
        )

    fields = {
        "movement_id": movement_id,
        "bin_id": bin_id,
        "batch_id": batch_id,
        "sku_id": sku_id,
        "movement_type": movement_type,
        "reference_type": reference_type,
        "reference_id": reference_id,
    }

    for field_name, value in fields.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} must be a nonempty string.")

    if (
        isinstance(quantity_delta, bool)
        or not isinstance(quantity_delta, int)
        or quantity_delta == 0
    ):
        raise ValueError("quantity_delta must be a nonzero integer.")

    try:
        timestamp = datetime.fromisoformat(occurred_at)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "occurred_at must be an ISO 8601 timestamp."
        ) from exc

    if timestamp.utcoffset() is None:
        raise ValueError("occurred_at must include a timezone.")

    # The blueprint stores timestamps in UTC. Accept equivalent UTC
    # representations such as Z or +00:00, but reject other offsets.
    if timestamp.utcoffset().total_seconds() != 0:
        raise ValueError("occurred_at must be in UTC.")

    # A savepoint keeps the balance and ledger together even if a caller
    # catches an exception before leaving the surrounding transaction.
    connection.execute("SAVEPOINT inventory_movement")

    try:
        row = connection.execute(
            """
            SELECT quantity, sku_id
            FROM stock_balances
            WHERE bin_id = ? AND batch_id = ?
            """,
            (bin_id, batch_id),
        ).fetchone()

        if row is None:
            if quantity_delta < 0:
                raise ValueError(
                    "Cannot remove stock from a missing balance."
                )

            connection.execute(
                """
                INSERT INTO stock_balances (
                    bin_id,
                    batch_id,
                    sku_id,
                    quantity
                )
                VALUES (?, ?, ?, ?)
                """,
                (bin_id, batch_id, sku_id, quantity_delta),
            )
        else:
            if row["sku_id"] != sku_id:
                raise ValueError(
                    "The existing balance belongs to a different SKU."
                )

            new_quantity = row["quantity"] + quantity_delta

            if new_quantity < 0:
                raise ValueError("Insufficient physical stock.")

            connection.execute(
                """
                UPDATE stock_balances
                SET quantity = ?
                WHERE bin_id = ? AND batch_id = ?
                """,
                (new_quantity, bin_id, batch_id),
            )

        connection.execute(
            """
            INSERT INTO inventory_movements (
                movement_id,
                bin_id,
                batch_id,
                sku_id,
                quantity_delta,
                movement_type,
                occurred_at,
                reference_type,
                reference_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                movement_id,
                bin_id,
                batch_id,
                sku_id,
                quantity_delta,
                movement_type,
                occurred_at,
                reference_type,
                reference_id,
            ),
        )

    except BaseException:
        connection.execute("ROLLBACK TO SAVEPOINT inventory_movement")
        connection.execute("RELEASE SAVEPOINT inventory_movement")
        raise
    else:
        connection.execute("RELEASE SAVEPOINT inventory_movement")