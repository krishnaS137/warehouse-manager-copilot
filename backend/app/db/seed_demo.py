import argparse

from app.core.clock import RequestClock
from app.core.config import load_settings
from app.db.schema import initialize_database
from app.services.demo_seed import DemoSeedError, seed_demo_data


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a small fictional demo dataset."
    )

    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Confirm that you want to seed an empty database.",
    )

    args = parser.parse_args()

    if not args.confirm:
        print(
            "No data changed. Re-run with --confirm to seed "
            "an empty database."
        )
        return 1

    settings = load_settings()

    # Creates or migrates schema; does not delete existing records.
    initialize_database(settings.database_path)

    try:
        count = seed_demo_data(
            settings.database_path,
            clock=RequestClock.capture(),
        )
    except DemoSeedError as exc:
        print(str(exc))
        return 1

    print(f"Created {count} fictional demo batches.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())