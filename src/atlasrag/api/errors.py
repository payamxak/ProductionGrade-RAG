import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

logger = logging.getLogger("atlasrag")


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    headers: Mapping[str, str] | None = None,
    fields: list[dict[str, str]] | None = None,
) -> JSONResponse:
    request_id = request.state.request_id
    request.state.error_code = code
    return JSONResponse(
        {
            "error": {"code": code, "message": message, "fields": fields or []},
            "request_id": request_id,
        },
        status_code=status,
        headers={**(headers or {}), "X-Request-ID": request_id, "Cache-Control": "no-store"},
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> JSONResponse:
        return error_response(request, exc.status, exc.code, exc.message, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [{"field": str(item["loc"][0]), "type": item["type"]} for item in exc.errors()]
        return error_response(
            request, 422, "validation_error", "Check the request fields.", fields=fields
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        messages = {
            401: "Authentication required.",
            404: "Resource not found.",
            405: "Method not allowed.",
            413: "Request body is too large.",
            429: "Too many requests.",
        }
        return error_response(
            request,
            exc.status_code,
            f"http_{exc.status_code}",
            messages.get(exc.status_code, "Request could not be completed."),
            exc.headers,
        )
