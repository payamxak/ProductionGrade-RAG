import logging
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from atlasrag.api.errors import error_response
from atlasrag.metrics import HTTP_REQUESTS, HTTP_SECONDS

logger = logging.getLogger("atlasrag")


class RequestContext:
    def __init__(self, app: ASGIApp, max_upload_bytes: int) -> None:
        self.app = app
        self.max_upload_bytes = max_upload_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        start = perf_counter()
        status = 500
        started = False
        error_code = None
        headers = Headers(scope=scope)
        upload = scope["method"] == "POST" and scope["path"].endswith("/documents")
        body_limit = 64 * 1024 + (self.max_upload_bytes if upload else 0)
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > body_limit:
                raise HTTPException(413)
            return message

        async def send_with_context(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Cache-Control"] = "no-store"
                started = True
            await send(message)

        try:
            length = headers.get("content-length")
            if length is not None and (
                not length.isascii() or not length.isdigit() or len(length) > 15
            ):
                response = error_response(
                    Request(scope), 400, "invalid_length", "Invalid Content-Length header."
                )
                await response(scope, receive, send_with_context)
            elif length is not None and int(length) > body_limit:
                response = error_response(
                    Request(scope), 413, "payload_too_large", "Request body is too large."
                )
                await response(scope, receive, send_with_context)
            else:
                await self.app(scope, limited_receive, send_with_context)
        except Exception as exc:
            error_code = "internal_error"
            logger.error(
                "unhandled_request",
                extra={"request_id": request_id, "exception_type": type(exc).__name__},
            )
            if started:
                raise RuntimeError("Response interrupted") from None
            response = error_response(
                Request(scope), 500, error_code, "An internal error occurred."
            )
            await response(scope, receive, send_with_context)
        finally:
            route = scope.get("route")
            operation = getattr(route, "path", "unmatched")
            duration = perf_counter() - start
            method = scope["method"]
            if method not in {"GET", "POST", "PATCH", "DELETE", "OPTIONS", "HEAD", "PUT"}:
                method = "OTHER"
            HTTP_REQUESTS.labels(operation, method, str(status)).inc()
            HTTP_SECONDS.labels(operation, method).observe(duration)
            logger.info(
                "http_request",
                extra={
                    "request_id": request_id,
                    "operation": operation,
                    "status": status,
                    "outcome": "error" if status >= 400 else "success",
                    "error_code": scope["state"].get("error_code", error_code),
                    "duration_ms": round(duration * 1000, 2),
                },
            )
