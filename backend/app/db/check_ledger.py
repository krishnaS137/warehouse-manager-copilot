from contextlib import closing

from app.core.config import load_settings
from app.db.connection import connect_database
from app.services.stock_reconciliation import reconcile_stock


def main() -> int:
    settings = load_settings()

    if not settings.database_path.is_file():
        print(
            "Database does not exist. Initialize it before "
            "running reconciliation."
        )
        return 1

    with closing(connect_database(settings.database_path)) as connection:
        result = reconcile_stock(connection)

    if result.consistent:
        print("Stock balances match the recorded ledger totals.")
        return 0

    print("Stock/ledger differences found:")

    for difference in result.differences:
        print(
            f"- {difference.bin_id} / {difference.batch_id}: "
            f"balance={difference.balance_quantity}, "
            f"ledger={difference.ledger_quantity}, "
            f"difference={difference.difference}"
        )

    return 1


if __name__ == "__main__":
    raise SystemExit(main())