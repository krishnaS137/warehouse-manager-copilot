from typing import Any, Generic, TypeVar

from pydantic import BaseModel


T = TypeVar("T")


class ErrorInfo(BaseModel):
    """Safe error information returned to an API client."""

    code: str
    message: str
    details: dict[str, Any] | None = None


class ApiResponse(BaseModel, Generic[T]):
    """Common response envelope for business API endpoints."""

    success: bool
    data: T | None = None
    error: ErrorInfo | None = None


def success_response(data: T) -> ApiResponse[T]:
    return ApiResponse[T](
        success=True,
        data=data,
        error=None,
    )


def error_response(
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> ApiResponse[Any]:
    return ApiResponse[Any](
        success=False,
        data=None,
        error=ErrorInfo(
            code=code,
            message=message,
            details=details,
        ),
    )