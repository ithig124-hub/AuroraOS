"""Uniform JSON errors: {"error": {"code": "...", "message": "..."}}."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, fix: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fix = fix


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError):
        error = {"code": exc.code, "message": exc.message}
        if exc.fix:
            error["fix"] = exc.fix
        return JSONResponse(status_code=exc.status, content={"error": error})

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        location = ".".join(str(part) for part in first.get("loc", [])[1:])
        message = first.get("msg", "Invalid request.")
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "invalid_request", "message": f"{location}: {message}" if location else message}},
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        import traceback

        print(f"[aurora] unhandled error on {request.method} {request.url.path}: {exc!r}")
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error", "message": "Aurora could not complete that request."}},
        )
