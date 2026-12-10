from typing import Any


class AppError(Exception):
    """
    Base class for expected application errors.

    Only put safe, user-visible information in message and details.
    Never put secrets or raw provider exceptions here.
    """

    def __init__(
        self,
        *,
        code: str,
        message: str,
        status_code: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)

        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


class InvalidInputError(AppError):
    def __init__(
        self,
        message: str = "The request is invalid.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="INVALID_INPUT",
            message=message,
            status_code=400,
            details=details,
        )


class RecordNotFoundError(AppError):
    def __init__(
        self,
        message: str = "The requested record was not found.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="NOT_FOUND",
            message=message,
            status_code=404,
            details=details,
        )


class ConflictError(AppError):
    def __init__(
        self,
        message: str = "The request conflicts with current state.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="CONFLICT",
            message=message,
            status_code=409,
            details=details,
        )


class ServiceUnavailableError(AppError):
    def __init__(
        self,
        message: str = "The requested service is unavailable.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="SERVICE_UNAVAILABLE",
            message=message,
            status_code=503,
            details=details,
        )