from contextlib import closing

from app.db.connection import connect_database
from app.db.schema import SCHEMA_VERSION, initialize_database


def test_preview_tables_are_created(tmp_path) -> None:
    database_path = tmp_path / "warehouse.db"

    initialize_database(database_path)
    initialize_database(database_path)

    with closing(connect_database(database_path)) as connection:
        version = connection.execute(
            "PRAGMA user_version"
        ).fetchone()[0]

        rows = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()

    table_names = {row["name"] for row in rows}

    assert version == SCHEMA_VERSION == 7
    assert "previews" in table_names
    assert "preview_audit_events" in table_names