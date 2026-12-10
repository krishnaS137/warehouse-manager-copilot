from app.db.init_db import main


def test_init_command_creates_database(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    database_path = tmp_path / "local.db"

    monkeypatch.setenv(
        "WAREHOUSE_DB_PATH",
        str(database_path),
    )

    main()

    assert database_path.exists()
    assert "initialized or migrated successfully" in capsys.readouterr().out