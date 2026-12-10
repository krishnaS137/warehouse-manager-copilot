import sqlite3
from datetime import date

from app.domain.replenishment_checks import ReplenishmentFacts
from app.utils.errors import RecordNotFoundError


def read_replenishment_facts(
    connection: sqlite3.Connection,
    *,
    source_bin_id: str,
    batch_id: str,
    destination_bin_id: str,
) -> ReplenishmentFacts:
    """
    Read current facts for one possible replenishment line.

    The caller should use a consistent database transaction when these
    facts are used to prepare or execute an action.
    """
    source = connection.execute(
        """
        SELECT
            sb.sku_id,
            sb.batch_id,
            sb.bin_id,
            sb.quantity,
            src.warehouse_id,
            src.bin_category,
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
            ) AS picked_units,

            COALESCE(
                (
                    SELECT SUM(mc.quantity)
                    FROM movement_commitments AS mc
                    WHERE mc.source_bin_id = sb.bin_id
                      AND mc.batch_id = sb.batch_id
                      AND mc.status = 'ACTIVE'
                ),
                0
            ) AS movement_committed_units

        FROM stock_balances AS sb
        JOIN bins AS src
            ON src.bin_id = sb.bin_id
        JOIN batches AS b
            ON b.batch_id = sb.batch_id
           AND b.sku_id = sb.sku_id
        JOIN skus AS s
            ON s.sku_id = sb.sku_id

        WHERE sb.bin_id = ?
          AND sb.batch_id = ?
        """,
        (source_bin_id, batch_id),
    ).fetchone()

    if source is None:
        raise RecordNotFoundError(
            "The requested source batch balance was not found."
        )

    destination = connection.execute(
        """
        SELECT
            bin_id,
            warehouse_id,
            bin_category,
            assigned_sku_id,
            capacity_units
        FROM bins
        WHERE bin_id = ?
        """,
        (destination_bin_id,),
    ).fetchone()

    if destination is None:
        raise RecordNotFoundError(
            "The requested destination bin was not found."
        )

    occupied = connection.execute(
        """
        SELECT COALESCE(SUM(quantity), 0) AS total
        FROM stock_balances
        WHERE bin_id = ?
        """,
        (destination_bin_id,),
    ).fetchone()["total"]

    incoming = connection.execute(
        """
        SELECT COALESCE(SUM(quantity), 0) AS total
        FROM movement_commitments
        WHERE destination_bin_id = ?
          AND status = 'ACTIVE'
        """,
        (destination_bin_id,),
    ).fetchone()["total"]

    active_task = connection.execute(
        """
        SELECT task_id
        FROM tasks
        WHERE task_type = 'REPLENISHMENT'
          AND destination_bin_id = ?
          AND status IN ('OPEN', 'IN_PROGRESS')
        """,
        (destination_bin_id,),
    ).fetchone()

    return ReplenishmentFacts(
        sku_id=source["sku_id"],
        batch_id=source["batch_id"],
        is_perishable=bool(source["is_perishable"]),
        received_on=(
            date.fromisoformat(source["received_on"])
            if source["received_on"] is not None
            else None
        ),
        expires_on=(
            date.fromisoformat(source["expires_on"])
            if source["expires_on"] is not None
            else None
        ),
        quality_state=source["quality_state"],
        source_bin_id=source["bin_id"],
        source_warehouse_id=source["warehouse_id"],
        source_category=source["bin_category"],
        source_physical_units=source["quantity"],
        source_picked_units=source["picked_units"],
        source_movement_committed_units=(
            source["movement_committed_units"]
        ),
        destination_bin_id=destination["bin_id"],
        destination_warehouse_id=destination["warehouse_id"],
        destination_category=destination["bin_category"],
        destination_assigned_sku_id=destination["assigned_sku_id"],
        destination_capacity_units=destination["capacity_units"],
        destination_occupied_units=occupied,
        destination_incoming_committed_units=incoming,
        active_replenishment_task_id=(
            active_task["task_id"] if active_task else None
        ),
    )