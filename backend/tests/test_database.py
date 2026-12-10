import sqlite3
from contextlib import closing

import pytest

from app.db.connection import (
    connect_database,
    write_transaction,
)


def test_foreign_keys_are_enabled(tmp_path) -> None:
    database_path = tmp_path / "test.db"

    with closing(connect_database(database_path)) as connection:
        result = connection.execute(
            "PRAGMA foreign_keys"
        ).fetchone()

    assert result[0] == 1


def test_successful_transaction_commits(tmp_path) -> None:
    database_path = tmp_path / "test.db"

    with write_transaction(database_path) as connection:
        connection.execute(
            "CREATE TABLE example (name TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO example (name) VALUES (?)",
            ("warehouse",),
        )

    with closing(connect_database(database_path)) as connection:
        row = connection.execute(
            "SELECT name FROM example"
        ).fetchone()

    assert row["name"] == "warehouse"


def test_failed_transaction_rolls_back(tmp_path) -> None:
    database_path = tmp_path / "test.db"

    with write_transaction(database_path) as connection:
        connection.execute(
            "CREATE TABLE example (name TEXT NOT NULL)"
        )

    with pytest.raises(RuntimeError):
        with write_transaction(database_path) as connection:
            connection.execute(
                "INSERT INTO example (name) VALUES (?)",
                ("should_not_be_saved",),
            )

            raise RuntimeError("Simulated failure")

    with closing(connect_database(database_path)) as connection:
        result = connection.execute(
            "SELECT COUNT(*) AS total FROM example"
        ).fetchone()

    assert result["total"] == 0


def test_foreign_key_constraint_is_enforced(tmp_path) -> None:
    database_path = tmp_path / "test.db"

    with write_transaction(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE parent (
                id INTEGER PRIMARY KEY
            )
            """
        )

        connection.execute(
            """
            CREATE TABLE child (
                parent_id INTEGER NOT NULL,
                FOREIGN KEY (parent_id) REFERENCES parent(id)
            )
            """
        )

    with pytest.raises(sqlite3.IntegrityError):
        with write_transaction(database_path) as connection:
            connection.execute(
                "INSERT INTO child (parent_id) VALUES (?)",
                (999,),
            )