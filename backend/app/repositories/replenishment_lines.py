import sqlite3

from app.domain.replenishment_checks import ReplenishmentFacts
from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)
from app.repositories.replenishment import read_replenishment_facts


def read_replenishment_lines(
    connection: sqlite3.Connection,
    *,
    request: ReplenishmentAssessmentInput,
) -> list[ReplenishmentFacts]:
    return [
        read_replenishment_facts(
            connection,
            source_bin_id=line.source_bin_id,
            batch_id=line.batch_id,
            destination_bin_id=request.destination_bin_id,
        )
        for line in request.lines
    ]