from contextlib import closing

from app.db.connection import connect_database
from app.repositories.stock_age import get_wh01_stock_age_records


def test_repository_reads_wh01_but_not_wh02(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    with closing(connect_database(database_path)) as connection:
        records = get_wh01_stock_age_records(connection)

    assert [record.batch_id for record in records] == [
        "BATCH-KNOWN",
        "BATCH-UNKNOWN",
    ]


def test_repository_applies_sku_filter(
    stock_age_environment,
) -> None:
    _, database_path = stock_age_environment

    with closing(connect_database(database_path)) as connection:
        records = get_wh01_stock_age_records(
            connection,
            sku_id="NOT-PRESENT",
        )

    assert records == []