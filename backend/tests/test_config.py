from pathlib import Path

from app.core.config import BACKEND_DIR, load_settings


def test_default_database_path(monkeypatch) -> None:
    monkeypatch.delenv("WAREHOUSE_DB_PATH", raising=False)

    settings = load_settings()

    expected = (BACKEND_DIR / "data" / "warehouse.db").resolve()
    assert settings.database_path == expected


def test_relative_database_path_is_based_on_backend(
    monkeypatch,
) -> None:
    monkeypatch.setenv(
        "WAREHOUSE_DB_PATH",
        "temporary/custom.db",
    )

    settings = load_settings()

    expected = (
        BACKEND_DIR / "temporary" / "custom.db"
    ).resolve()

    assert settings.database_path == expected
    assert isinstance(settings.database_path, Path)