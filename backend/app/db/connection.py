import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def connect_database(database_path: str | Path) -> sqlite3.Connection:
    """
    Open a SQLite database connection.

    Foreign-key enforcement is enabled for every connection because
    SQLite does not enable it automatically for all connections.
    """
    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        database=str(path),
        timeout=5.0,
        isolation_level=None,
    )

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    return connection


@contextmanager
def write_transaction(
    database_path: str | Path,
) -> Iterator[sqlite3.Connection]:
    """
    Run a group of database writes as one transaction.

    All writes commit together on success. If an exception occurs,
    any uncommitted changes are rolled back.
    """
    connection = connect_database(database_path)

    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.close()