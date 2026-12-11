from fastapi import APIRouter, Query
from datetime import date
from app.api.dependencies import get_database_path
from app.tools.contracts import InsightToolRequest
from app.tools.runner import run_insight_tool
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
    Return the implemented age/expiry portion of INS-06.

    This is read-only and does not call an AI model.
    """
    insight = run_insight_tool(
        get_database_path(),
        request=InsightToolRequest(
            capability="INS-06",
            arguments={
                "sku_id": sku_id,
                "bin_id": bin_id,
            },
        ),
    )

    return success_response(insight)

@router.get("/daily-plan")
def get_daily_plan_insight(
    business_date: date | None = None,
):
    result = run_insight_tool(
        get_database_path(),
        request=InsightToolRequest(
            capability="INS-02",
            arguments={"business_date": business_date},
        ),
    )

    return success_response(result)


@router.get("/count-discrepancies")
def get_count_discrepancy_insight(
    sku_id: str | None = Query(default=None, min_length=1),
    bin_id: str | None = Query(default=None, min_length=1),
    zone_id: str | None = Query(default=None, min_length=1),
    start_date: date | None = None,
    end_date: date | None = None,
):
    result = run_insight_tool(
        get_database_path(),
        request=InsightToolRequest(
            capability="INS-07",
            arguments={
                "sku_id": sku_id,
                "bin_id": bin_id,
                "zone_id": zone_id,
                "start_date": start_date,
                "end_date": end_date,
            },
        ),
    )

    return success_response(result)

@router.get("/zone-capacity")
def get_zone_capacity_insight(
    zone_id: str | None = Query(
        default=None,
        min_length=1,
    ),
):
    result = run_insight_tool(
        get_database_path(),
        request=InsightToolRequest(
            capability="INS-05",
            arguments={"zone_id": zone_id},
        ),
    )

    return success_response(result)

@router.get("/inbound")
def get_inbound_insight():
    result = run_insight_tool(
        get_database_path(),
        request=InsightToolRequest(
            capability="INS-01",
            arguments={},
        ),
    )

    return success_response(result)