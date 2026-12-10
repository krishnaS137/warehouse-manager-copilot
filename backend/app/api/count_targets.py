from contextlib import closing

from fastapi import APIRouter

from app.api.dependencies import get_database_path
from app.db.connection import connect_database
from app.domain.count_scope import CountScopeRequest
from app.services.count_targets import resolve_count_targets
from app.utils.responses import success_response


router = APIRouter(
    prefix="/api/count-targets",
    tags=["count targets"],
)


@router.post("/resolve")
def resolve_count_targets_endpoint(request: CountScopeRequest):
    """
    Resolve count targets without creating tasks or previews.
    """
    with closing(connect_database(get_database_path())) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")

        try:
            result = resolve_count_targets(
                connection,
                request=request,
            )
        finally:
            if connection.in_transaction:
                connection.rollback()

    return success_response(result)