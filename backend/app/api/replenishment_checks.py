from contextlib import closing

from fastapi import APIRouter

from app.api.dependencies import get_database_path
from app.core.clock import RequestClock
from app.db.connection import connect_database
from app.domain.replenishment_inputs import (
    ReplenishmentAssessmentInput,
)
from app.services.replenishment_assessment import (
    assess_replenishment_request,
)
from app.utils.responses import success_response


router = APIRouter(
    prefix="/api/replenishment",
    tags=["replenishment"],
)


@router.post("/assessment")
def assess_replenishment_endpoint(
    request: ReplenishmentAssessmentInput,
):
    """
    Read-only partial assessment.

    This endpoint does not create a preview, task or commitment.
    """
    clock = RequestClock.capture()

    with closing(connect_database(get_database_path())) as connection:
        connection.execute("BEGIN")

        try:
            result = assess_replenishment_request(
                connection,
                request=request,
                clock=clock,
            )
        finally:
            if connection.in_transaction:
                connection.rollback()

    return success_response(result)