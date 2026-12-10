from fastapi import APIRouter

from app.api.dependencies import get_database_path
from app.services.tasks import read_task
from app.utils.responses import success_response


router = APIRouter(
    prefix="/api/tasks",
    tags=["tasks"],
)


@router.get("/{task_id}")
def get_task_endpoint(task_id: str):
    """Read a task without modifying warehouse data."""
    result = read_task(
        get_database_path(),
        task_id=task_id,
    )

    return success_response(result)