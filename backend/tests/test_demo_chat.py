import sys

from app.ai import demo_chat


def test_demo_chat_refuses_missing_database(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    database_path = tmp_path / "missing.db"

    monkeypatch.setenv(
        "WAREHOUSE_DB_PATH",
        str(database_path),
    )

    monkeypatch.setattr(
        sys,
        "argv",
        ["demo_chat", "Show stock age"],
    )

    result = demo_chat.main()

    assert result == 1
    assert "Database not found" in capsys.readouterr().out
    assert not database_path.exists()