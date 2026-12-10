from contextlib import closing

import pytest

from app.db.connection import connect_database, write_transaction
from app.db.schema import initialize_database
from app.domain.references import (
    DisplayedItem,
    resolve_displayed_position,
)
from app.repositories.conversations import create_conversation
from app.repositories.result_lists import (
    get_displayed_result,
    mark_result_displayed,
    save_result_list,
)
from app.utils.errors import RecordNotFoundError


@pytest.fixture
def context_database(tmp_path):
    database_path = tmp_path / "warehouse.db"
    initialize_database(database_path)

    with write_transaction(database_path) as connection:
        create_conversation(
            connection,
            conversation_id="CONV-01",
            created_at_utc="2026-03-01T00:00:00Z",
        )

        create_conversation(
            connection,
            conversation_id="CONV-02",
            created_at_utc="2026-03-01T00:00:00Z",
        )

    return database_path


def save_list(
    connection,
    *,
    conversation_id,
    result_id,
    result_type,
    entity_ids,
):
    save_result_list(
        connection,
        conversation_id=conversation_id,
        result_id=result_id,
        result_type=result_type,
        created_at_utc="2026-03-01T00:00:00Z",
        items=tuple(
            DisplayedItem("order", entity_id)
            for entity_id in entity_ids
        ),
    )


def acknowledge(connection, conversation_id, result_id):
    mark_result_displayed(
        connection,
        conversation_id=conversation_id,
        result_id=result_id,
        displayed_at_utc="2026-03-01T00:01:00Z",
    )


def test_saved_but_not_displayed_list_is_not_resolved(
    context_database,
) -> None:
    with write_transaction(context_database) as connection:
        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-01",
            result_type="orders",
            entity_ids=["ORDER-A"],
        )

    with closing(connect_database(context_database)) as connection:
        with pytest.raises(RecordNotFoundError):
            get_displayed_result(
                connection,
                conversation_id="CONV-01",
                result_type="orders",
            )


def test_latest_relevant_displayed_list_is_selected(
    context_database,
) -> None:
    with write_transaction(context_database) as connection:
        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-OLD",
            result_type="orders",
            entity_ids=["ORDER-A"],
        )
        acknowledge(connection, "CONV-01", "RESULT-OLD")

        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-NEW",
            result_type="orders",
            entity_ids=["ORDER-B", "ORDER-A"],
        )
        acknowledge(connection, "CONV-01", "RESULT-NEW")

    with closing(connect_database(context_database)) as connection:
        result = get_displayed_result(
            connection,
            conversation_id="CONV-01",
            result_type="orders",
        )

    assert result.result_id == "RESULT-NEW"
    assert resolve_displayed_position(result, 1).entity_id == "ORDER-B"


def test_explicit_historical_result_is_honored(
    context_database,
) -> None:
    with write_transaction(context_database) as connection:
        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-OLD",
            result_type="orders",
            entity_ids=["ORDER-A"],
        )
        acknowledge(connection, "CONV-01", "RESULT-OLD")

        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-NEW",
            result_type="orders",
            entity_ids=["ORDER-B"],
        )
        acknowledge(connection, "CONV-01", "RESULT-NEW")

    with closing(connect_database(context_database)) as connection:
        result = get_displayed_result(
            connection,
            conversation_id="CONV-01",
            result_type="orders",
            result_id="RESULT-OLD",
        )

    assert result.result_id == "RESULT-OLD"
    assert result.items[0].entity_id == "ORDER-A"


def test_other_result_type_does_not_replace_relevant_list(
    context_database,
) -> None:
    with write_transaction(context_database) as connection:
        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-ORDERS",
            result_type="orders",
            entity_ids=["ORDER-A"],
        )
        acknowledge(connection, "CONV-01", "RESULT-ORDERS")

        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-TASKS",
            result_type="tasks",
            entity_ids=["TASK-A"],
        )
        acknowledge(connection, "CONV-01", "RESULT-TASKS")

    with closing(connect_database(context_database)) as connection:
        result = get_displayed_result(
            connection,
            conversation_id="CONV-01",
            result_type="orders",
        )

    assert result.result_id == "RESULT-ORDERS"


def test_result_cannot_be_read_from_another_conversation(
    context_database,
) -> None:
    with write_transaction(context_database) as connection:
        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-01",
            result_type="orders",
            entity_ids=["ORDER-A"],
        )
        acknowledge(connection, "CONV-01", "RESULT-01")

    with closing(connect_database(context_database)) as connection:
        with pytest.raises(RecordNotFoundError):
            get_displayed_result(
                connection,
                conversation_id="CONV-02",
                result_type="orders",
                result_id="RESULT-01",
            )


def test_repeated_display_acknowledgement_is_safe(
    context_database,
) -> None:
    with write_transaction(context_database) as connection:
        save_list(
            connection,
            conversation_id="CONV-01",
            result_id="RESULT-01",
            result_type="orders",
            entity_ids=["ORDER-A"],
        )

        acknowledge(connection, "CONV-01", "RESULT-01")
        acknowledge(connection, "CONV-01", "RESULT-01")

    with closing(connect_database(context_database)) as connection:
        count = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM displayed_result_events
            WHERE result_id = ?
            """,
            ("RESULT-01",),
        ).fetchone()["total"]

    assert count == 1