import sys

from app.db.seed_demo import main


def test_seed_command_requires_confirmation(
    monkeypatch,
    capsys,
) -> None:
    monkeypatch.setattr(sys, "argv", ["seed_demo"])

    result = main()

    assert result == 1
    assert "No data changed" in capsys.readouterr().out


def test_seed_command_runs_with_confirmation(
    tmp_path,
    monkeypatch,
    capsys,
) -> None:
    database_path = tmp_path / "demo.db"

    monkeypatch.setenv(
        "WAREHOUSE_DB_PATH",
        str(database_path),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["seed_demo", "--confirm"],
    )

    result = main()

    assert result == 0
    assert "Created 3 fictional demo batches" in capsys.readouterr().out