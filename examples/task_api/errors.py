"""Public Problem Details responses with safe, fixed messages."""

from collections.abc import Mapping
from http import HTTPStatus

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

_DETAILS = {
    400: "The request body must be valid JSON.",
    401: "Valid authentication is required.",
    403: "The action is forbidden.",
    404: "The resource was not found.",
    405: "The method is not allowed.",
    409: "The action conflicts with the current resource state.",
    415: "The request requires application/json.",
    422: "The request contains invalid values.",
    500: "The request could not be completed.",
    503: "The database is not ready.",
}


def problem(status: int, headers: Mapping[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        media_type="application/problem+json",
        headers=headers,
        content={
            "type": "about:blank",
            "title": HTTPStatus(status).phrase,
            "status": status,
            "detail": _DETAILS.get(status, "The request was rejected."),
        },
    )


def unauthorized() -> HTTPException:
    return HTTPException(401, headers={"WWW-Authenticate": "Bearer"})


async def validation_error(request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, RequestValidationError):
        raise error
    malformed_json = any(item["type"] == "json_invalid" for item in error.errors())
    return problem(400 if malformed_json else 422)
