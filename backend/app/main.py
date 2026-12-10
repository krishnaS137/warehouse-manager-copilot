from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.utils.errors import AppError
from app.utils.responses import error_response
from app.api.conversations import router as conversations_router
from app.api.previews import router as previews_router
from app.api.insights import router as insights_router
from app.api.tasks import router as tasks_router
from app.api.order_priority import router as order_priority_router
from app.api.approvals import router as approvals_router
from app.api.replenishment_checks import router as replenishment_router
from app.api.count_targets import router as count_targets_router
app = FastAPI(
    title="Warehouse Manager Copilot API",
    version="0.1.0",
)

app.include_router(conversations_router)
app.include_router(previews_router)
app.include_router(insights_router)
app.include_router(tasks_router)
app.include_router(order_priority_router)
app.include_router(approvals_router)
app.include_router(replenishment_router)
app.include_router(count_targets_router)

@app.exception_handler(AppError)
async def handle_app_error(
    request: Request,
    exc: AppError,
) -> JSONResponse:
    """
    Convert expected application errors to our API response format.

    The request parameter is required by FastAPI's handler interface.
    """
    response = error_response(
        code=exc.code,
        message=exc.message,
        details=exc.details,
    )

    return JSONResponse(
        status_code=exc.status_code,
        content=response.model_dump(mode="json"),
    )


@app.get("/api/health")
def health_check() -> dict[str, str]:
    """
    Confirm that the API process is running.

    This does not yet check the database or AI providers.
    """
    return {"status": "ok"}