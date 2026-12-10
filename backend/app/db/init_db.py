from app.core.config import load_settings
from app.db.schema import initialize_database


def main() -> None:
    settings = load_settings()

    initialize_database(settings.database_path)

    print(
        "Database initialized or migrated successfully: "
        f"{settings.database_path}"
    )


if __name__ == "__main__":
    main()