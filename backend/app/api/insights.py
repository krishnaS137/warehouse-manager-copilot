from contextlib import closing

from fastapi import APIRouter, Query

from app.api.dependencies import get_database_path
from app.core.clock import RequestClock
from app.db.connection import connect_database
from app.services.stock_age import build_stock_age_insight
from app.utils.responses import success_response


router = APIRouter(
    prefix="/api/insights",
    tags=["insights"],
)


@router.get("/stock-age")
def get_stock_age_insight(
    sku_id: str | None = Query(default=None, min_length=1),
    bin_id: str | None = Query(default=None, min_length=1),
):
    """
    Return the currently implemented age/expiry part of INS-06.

    This endpoint is read-only and does not call an AI model.
    """
    clock = RequestClock.capture()

    with closing(connect_database(get_database_path())) as connection:
        insight = build_stock_age_insight(
            connection,
            clock=clock,
            sku_id=sku_id,
            bin_id=bin_id,
        )

    return success_response(insight)