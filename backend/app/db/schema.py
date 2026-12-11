import sqlite3
from pathlib import Path

from app.db.connection import write_transaction
from app.db.migrations import (
    migrate_to_version_2,
    migrate_to_version_3,
    migrate_to_version_4,
)
from app.db.migrations_v5 import migrate_to_version_5
from app.db.migrations_v6 import migrate_to_version_6
from app.db.migrations_v7 import migrate_to_version_7
from app.db.migrations_v8 import migrate_to_version_8
from app.db.migrations_v9 import migrate_to_version_9
from app.db.migrations_v10 import migrate_to_version_10
from app.db.migrations_v11 import migrate_to_version_11
from app.db.migrations_v12 import migrate_to_version_12
from app.db.migrations_v13 import migrate_to_version_13
SCHEMA_VERSION = 13

def _create_version_1(connection: sqlite3.Connection) -> None:
    """
    Create the first version of the warehouse schema    
    """

    connection.execute(
        """
        CREATE TABLE warehouses(
            warehouse_id TEXT PRIMARY KEY, 
            name TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE skus (
            sku_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            is_perishable INTEGER NOT NULL
                CHECK (is_perishable IN (0, 1))
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE bins (
            bin_id TEXT PRIMARY KEY,
            warehouse_id TEXT NOT NULL,
            name TEXT NOT NULL,
            assigned_sku_id TEXT,

            FOREIGN KEY (warehouse_id)
                REFERENCES warehouses(warehouse_id),

            FOREIGN KEY (assigned_sku_id)
                REFERENCES skus(sku_id),

            UNIQUE (bin_id, assigned_sku_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE batches (
            batch_id TEXT PRIMARY KEY,
            sku_id TEXT NOT NULL,
            received_on TEXT,
            expires_on TEXT,
            quality_state TEXT NOT NULL DEFAULT 'UNASSESSED'
                CHECK (
                    quality_state IN ('UNASSESSED', 'PASS', 'FAIL')
                ),

            FOREIGN KEY (sku_id)
                REFERENCES skus(sku_id),

            UNIQUE (batch_id, sku_id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE stock_balances (
            bin_id TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            sku_id TEXT NOT NULL,
            quantity INTEGER NOT NULL
                CHECK (
                    typeof(quantity) = 'integer'
                    AND quantity >= 0
                ),

            PRIMARY KEY (bin_id, batch_id),

            FOREIGN KEY (bin_id, sku_id)
                REFERENCES bins(bin_id, assigned_sku_id),

            FOREIGN KEY (batch_id, sku_id)
                REFERENCES batches(batch_id, sku_id)
        )
        """
    )

def initialize_database(database_path: str | Path) -> None:
    """
    Initialize or migrate a database to the supported schema version.

    All required migrations run in one transaction. Unknown newer
    versions are refused rather than silently modified.
    """
    with write_transaction(database_path) as connection:
        current_version = connection.execute(
            "PRAGMA user_version"
        ).fetchone()[0]

        if current_version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Unsupported database schema version: "
                f"{current_version}"
            )

        if current_version == 0:
            _create_version_1(connection)
            connection.execute("PRAGMA user_version = 1")
            current_version = 1

        if current_version == 1:
            migrate_to_version_2(connection)
            connection.execute("PRAGMA user_version = 2")
            current_version = 2
        if current_version == 2:
            migrate_to_version_3(connection)
            connection.execute("PRAGMA user_version = 3")
            current_version = 3
        if current_version == 3:
            migrate_to_version_4(connection)
            connection.execute("PRAGMA user_version = 4")
            current_version = 4
        if current_version == 4:
            migrate_to_version_5(connection)
            connection.execute("PRAGMA user_version = 5")
            current_version = 5
        if current_version == 5:
            migrate_to_version_6(connection)
            connection.execute("PRAGMA user_version = 6")
            current_version = 6
        if current_version == 6:
            migrate_to_version_7(connection)
            connection.execute("PRAGMA user_version = 7")
            current_version = 7
        if current_version == 7:
            migrate_to_version_8(connection)
            connection.execute("PRAGMA user_version = 8")
            current_version = 8
        if current_version == 8:
            migrate_to_version_9(connection)
            connection.execute("PRAGMA user_version = 9")
            current_version = 9
        if current_version == 9:
            migrate_to_version_10(connection)
            connection.execute("PRAGMA user_version = 10")
            current_version = 10
        if current_version == 10:
            migrate_to_version_11(connection)
            connection.execute("PRAGMA user_version = 11")
            current_version = 11
        if current_version == 11:
            migrate_to_version_12(connection)
            connection.execute("PRAGMA user_version = 12")
            current_version = 12
        if current_version == 12:
            migrate_to_version_13(connection)
            connection.execute("PRAGMA user_version = 13")
            current_version = 13
        if current_version != SCHEMA_VERSION:
            raise RuntimeError(
                f"Unsupported database schema version: "
                f"{current_version}"
            )