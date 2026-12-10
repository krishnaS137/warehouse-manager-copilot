from app.db.check_ledger import main
from app.db.schema import initialize_database


def test_check_ledger_refuses_missing_database(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    database_path = tmp_path / "missing.db"

    monkeypatch.setenv(
        "WAREHOUSE_DB_PATH",
        str(database_path),
    )

    result = main()

    assert result == 1
    assert "Database does not exist" in capsys.readouterr().out
    assert not database_path.exists()


def test_check_ledger_reports_matching_database(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    monkeypatch.setenv(
        "WAREHOUSE_DB_PATH",
        str(database_path),
    )

    result = main()

    assert result == 0
    assert "match the recorded ledger totals" in capsys.readouterr().out