from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.schemas.payments import PaymentError, PaymentErrorResponse, ValidationIssue


def error_response(
    status_code: int, error: PaymentError, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        PaymentErrorResponse(error=error).model_dump(mode="json"),
        status_code=status_code,
        headers=headers,
    )


async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
    codes = {400: "bad_request", 401: "unauthorized", 404: "not_found", 405: "method_not_allowed"}
    return error_response(
        exc.status_code,
        PaymentError(code=codes.get(exc.status_code, "http_error"), message=str(exc.detail)),
        exc.headers,
    )


async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    details = [
        ValidationIssue(location=list(issue["loc"]), message=issue["msg"]) for issue in exc.errors()
    ]
    return error_response(
        422,
        PaymentError(code="validation_error", message="Request validation failed", details=details),
    )


async def internal_error(_: Request, _exc: Exception) -> JSONResponse:
    return error_response(500, PaymentError(code="internal_error", message="Internal server error"))
