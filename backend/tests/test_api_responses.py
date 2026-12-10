from fastapi.testclient import TestClient

from app.main import app
from app.utils.errors import (
    ConflictError,
    InvalidInputError,
    RecordNotFoundError,
    ServiceUnavailableError,
)
from app.utils.responses import error_response, success_response


def test_success_response_has_expected_shape() -> None:
    response = success_response({"order_id": "ORDER-01"})

    assert response.model_dump() == {
        "success": True,
        "data": {"order_id": "ORDER-01"},
        "error": None,
    }


def test_error_response_has_expected_shape() -> None:
    response = error_response(
        code="CONFLICT",
        message="A task already exists.",
        details={"task_id": "TASK-01"},
    )

    assert response.model_dump() == {
        "success": False,
        "data": None,
        "error": {
            "code": "CONFLICT",
            "message": "A task already exists.",
            "details": {"task_id": "TASK-01"},
        },
    }


def test_custom_errors_have_expected_codes_and_statuses() -> None:
    errors = [
        (InvalidInputError(), "INVALID_INPUT", 400),
        (RecordNotFoundError(), "NOT_FOUND", 404),
        (ConflictError(), "CONFLICT", 409),
        (ServiceUnavailableError(), "SERVICE_UNAVAILABLE", 503),
    ]

    for error, expected_code, expected_status in errors:
        assert error.code == expected_code
        assert error.status_code == expected_status


def test_fastapi_formats_app_error() -> None:
    # This temporary route is added for this test and then removed.
    route_path = "/test-custom-error"

    @app.get(route_path)
    def temporary_error_route() -> None:
        raise ConflictError(
            "A task already exists.",
            details={"task_id": "TASK-01"},
        )

    try:
        with TestClient(app) as client:
            response = client.get(route_path)

        assert response.status_code == 409
        assert response.json() == {
            "success": False,
            "data": None,
            "error": {
                "code": "CONFLICT",
                "message": "A task already exists.",
                "details": {"task_id": "TASK-01"},
            },
        }
    finally:
        app.router.routes[:] = [
            route
            for route in app.router.routes
            if getattr(route, "path", None) != route_path
        ]