from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class Problem(HTTPException):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False):
        super().__init__(status, {"code": code, "message": message, "retryable": retryable})


def envelope(request: Request, status: int, code: str, message: str, retryable=False):
    return JSONResponse(status_code=status, content={"error": {
        "code": code, "message": message, "retryable": retryable,
        "request_id": getattr(request.state, "request_id", ""), "details": {},
    }})


async def http_error(request: Request, exc: HTTPException):
    detail = exc.detail
    if isinstance(detail, dict) and "message" in detail:
        return envelope(request, exc.status_code, **detail)
    code = detail.get("code", "REQUEST_FAILED") if isinstance(detail, dict) else str(detail)
    labels = {401: "Sign in to continue.", 404: "Resource not found.",
              400: "The request could not be completed. Check your details."}
    message = detail.get("reason") if isinstance(detail, dict) else None
    return envelope(request, exc.status_code, code, message or labels.get(exc.status_code, code))


async def validation_error(request: Request, exc: RequestValidationError):
    # Pydantic input values may include passwords; never echo them back or log them.
    fields = ", ".join(".".join(str(p) for p in e["loc"]) for e in exc.errors())
    return envelope(request, 422, "VALIDATION_ERROR", f"Invalid request field(s): {fields}.")
