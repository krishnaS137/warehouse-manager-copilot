import sqlite3


def migrate_to_version_2(connection: sqlite3.Connection) -> None:
    """
    Add the inventory movement ledger.

    The caller owns the transaction. This function must not commit
    independently.
    """
    connection.execute(
        """
        CREATE TABLE inventory_movements (
            movement_id TEXT PRIMARY KEY,

            bin_id TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            sku_id TEXT NOT NULL,

            quantity_delta INTEGER NOT NULL
                CHECK (
                    typeof(quantity_delta) = 'integer'
                    AND quantity_delta != 0
                ),

            movement_type TEXT NOT NULL
                CHECK (
                    movement_type IN (
                        'OPENING',
                        'RECEIPT',
                        'PUTAWAY',
                        'REPLENISHMENT',
                        'TRANSFER',
                        'ADJUSTMENT',
                        'QUARANTINE',
                        'DISPOSAL',
                        'DISPATCH',
                        'RETURN'
                    )
                ),

            occurred_at TEXT NOT NULL,
            reference_type TEXT NOT NULL,
            reference_id TEXT NOT NULL,

            FOREIGN KEY (bin_id, sku_id)
                REFERENCES bins(bin_id, assigned_sku_id),

            FOREIGN KEY (batch_id, sku_id)
                REFERENCES batches(batch_id, sku_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TRIGGER inventory_movements_no_update
        BEFORE UPDATE ON inventory_movements
        BEGIN
            SELECT RAISE(
                ABORT,
                'Inventory movements cannot be updated'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER inventory_movements_no_delete
        BEFORE DELETE ON inventory_movements
        BEGIN
            SELECT RAISE(
                ABORT,
                'Inventory movements cannot be deleted'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_inventory_movements_batch_bin
        ON inventory_movements (batch_id, bin_id)
        """
    )

def migrate_to_version_3(connection: sqlite3.Connection) -> None:
    """
    Add orders, order lines and picked-stock commitments.

    The caller owns the transaction.
    """
    connection.execute(
        """
        CREATE TABLE orders (
            order_id TEXT PRIMARY KEY,

            status TEXT NOT NULL
                CHECK (
                    status IN (
                        'OPEN',
                        'PICKING',
                        'PICKED',
                        'PACKED',
                        'DISPATCHED',
                        'CANCELLED'
                    )
                ),

            priority TEXT NOT NULL
                CHECK (
                    priority IN (
                        'URGENT',
                        'HIGH',
                        'NORMAL',
                        'LOW'
                    )
                ),

            dispatch_deadline_utc TEXT
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE order_lines (
            order_id TEXT NOT NULL,
            line_no INTEGER NOT NULL
                CHECK (
                    typeof(line_no) = 'integer'
                    AND line_no > 0
                ),

            sku_id TEXT NOT NULL,

            ordered_quantity INTEGER NOT NULL
                CHECK (
                    typeof(ordered_quantity) = 'integer'
                    AND ordered_quantity > 0
                ),

            PRIMARY KEY (order_id, line_no),

            UNIQUE (order_id, line_no, sku_id),

            FOREIGN KEY (order_id)
                REFERENCES orders(order_id),

            FOREIGN KEY (sku_id)
                REFERENCES skus(sku_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE pick_commitments (
            commitment_id TEXT PRIMARY KEY,

            order_id TEXT NOT NULL,
            line_no INTEGER NOT NULL,
            sku_id TEXT NOT NULL,

            batch_id TEXT NOT NULL,
            source_bin_id TEXT NOT NULL,

            quantity INTEGER NOT NULL
                CHECK (
                    typeof(quantity) = 'integer'
                    AND quantity > 0
                ),

            source_pick_task_id TEXT NOT NULL,
            recorded_at_utc TEXT NOT NULL,

            status TEXT NOT NULL DEFAULT 'ACTIVE'
                CHECK (
                    status IN ('ACTIVE', 'DISPATCHED')
                ),

            FOREIGN KEY (order_id, line_no, sku_id)
                REFERENCES order_lines(order_id, line_no, sku_id),

            FOREIGN KEY (batch_id, sku_id)
                REFERENCES batches(batch_id, sku_id),

            FOREIGN KEY (source_bin_id, sku_id)
                REFERENCES bins(bin_id, assigned_sku_id)
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_pick_commitments_source
        ON pick_commitments (
            source_bin_id,
            batch_id,
            status
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_pick_commitments_order_line
        ON pick_commitments (
            order_id,
            line_no
        )
        """
    )

    connection.execute(
        """
        CREATE TRIGGER pick_commitments_no_overpick_insert
        BEFORE INSERT ON pick_commitments
        WHEN NEW.quantity + COALESCE(
            (
                SELECT SUM(quantity)
                FROM pick_commitments
                WHERE order_id = NEW.order_id
                  AND line_no = NEW.line_no
            ),
            0
        ) > (
            SELECT ordered_quantity
            FROM order_lines
            WHERE order_id = NEW.order_id
              AND line_no = NEW.line_no
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Picked quantity exceeds order line quantity'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER pick_commitments_no_overpick_update
        BEFORE UPDATE OF quantity, order_id, line_no
        ON pick_commitments
        WHEN NEW.quantity + COALESCE(
            (
                SELECT SUM(quantity)
                FROM pick_commitments
                WHERE order_id = NEW.order_id
                  AND line_no = NEW.line_no
                  AND commitment_id != OLD.commitment_id
            ),
            0
        ) > (
            SELECT ordered_quantity
            FROM order_lines
            WHERE order_id = NEW.order_id
              AND line_no = NEW.line_no
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Picked quantity exceeds order line quantity'
            );
        END
        """
    )

    connection.execute(
        """
        CREATE TRIGGER order_lines_no_reduce_below_picked
        BEFORE UPDATE OF ordered_quantity ON order_lines
        WHEN NEW.ordered_quantity < COALESCE(
            (
                SELECT SUM(quantity)
                FROM pick_commitments
                WHERE order_id = OLD.order_id
                  AND line_no = OLD.line_no
            ),
            0
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'Order quantity cannot be reduced below picked quantity'
            );
        END
        """
    )

def migrate_to_version_4(connection: sqlite3.Connection) -> None:
    """
    Add conversation and displayed-result-list storage.

    The caller owns the transaction.
    """
    connection.execute(
        """
        CREATE TABLE conversations (
            conversation_id TEXT PRIMARY KEY,
            created_at_utc TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE result_lists (
            result_id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            result_type TEXT NOT NULL,
            created_at_utc TEXT NOT NULL,

            FOREIGN KEY (conversation_id)
                REFERENCES conversations(conversation_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE result_list_items (
            result_id TEXT NOT NULL,

            position INTEGER NOT NULL
                CHECK (
                    typeof(position) = 'integer'
                    AND position > 0
                ),

            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,

            PRIMARY KEY (result_id, position),

            FOREIGN KEY (result_id)
                REFERENCES result_lists(result_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE displayed_result_events (
            display_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            result_id TEXT NOT NULL UNIQUE,
            displayed_at_utc TEXT NOT NULL,

            FOREIGN KEY (result_id)
                REFERENCES result_lists(result_id)
        )
        """
    )

    connection.execute(
        """
        CREATE INDEX idx_result_lists_conversation_type
        ON result_lists (conversation_id, result_type)
        """
    )