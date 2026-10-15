import hashlib
import hmac
import secrets
import time
import uuid
from collections import defaultdict, deque

from fastapi import Request
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from .errors import Problem


def csrf_token(secret: str, session: str) -> str:
    nonce = secrets.token_urlsafe(32)
    signature = hmac.new(secret.encode(), f"{session}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return f"{nonce}.{signature}"


def valid_csrf(token: str, secret: str, session: str) -> bool:
    try:
        nonce, signature = token.split(".", 1)
    except ValueError:
        return False
    expected = hmac.new(secret.encode(), f"{session}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return len(nonce) >= 32 and hmac.compare_digest(expected, signature)


class SecurityMiddleware:
    def __init__(self, app, settings):
        self.app, self.settings = app, settings
        self.auth_hits = defaultdict(deque)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        request_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        headers = Headers(scope=scope)

        async def guarded_send(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).extend([
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cache-control", b"no-store"),
                    (b"content-security-policy", b"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
                ])
            await send(message)

        async def reject(status, code, message):
            response = JSONResponse({"error": {"code": code, "message": message,
                "retryable": status == 429, "request_id": request_id, "details": {}}},
                status_code=status, headers={"Retry-After": "60"} if status == 429 else None)
            await response(scope, receive, guarded_send)

        if headers.get("host", "").split(":")[0] not in {"127.0.0.1", "localhost", "testserver"}:
            return await reject(400, "HOST_INVALID", "This build only accepts local connections.")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = headers.get("origin")
            if origin and origin not in self.settings.allowed_origins:
                return await reject(403, "ORIGIN_INVALID", "This request origin is not allowed.")
            token = headers.get("x-csrf-token", "")
            session = request.cookies.get("rpa_session", "")
            if not valid_csrf(token, self.settings.auth_secret.get_secret_value(), session):
                return await reject(403, "CSRF_INVALID", "Refresh the page and try again.")
            if scope["path"].startswith("/api/v1/auth/"):
                instant = time.monotonic()
                # Bounded local limiter. Shared rate limiting is a public-release requirement.
                ip = scope.get("client", ("unknown",))[0]
                for key in list(self.auth_hits):
                    if not self.auth_hits[key] or self.auth_hits[key][-1] < instant - 60:
                        del self.auth_hits[key]
                if len(self.auth_hits) >= 1024 and ip not in self.auth_hits:
                    return await reject(429, "RATE_LIMIT", "Please wait before trying again.")
                hits = self.auth_hits[ip]
                while hits and hits[0] < instant - 60:
                    hits.popleft()
                if len(hits) >= self.settings.auth_requests_per_minute:
                    return await reject(429, "RATE_LIMIT", "Please wait before trying again.")
                hits.append(instant)
        max_body = 30 * 1024 * 1024
        try:
            if int(headers.get("content-length", "0")) > max_body:
                return await reject(413, "PAYLOAD_TOO_LARGE", "The request exceeds 30 MB.")
        except ValueError:
            return await reject(400, "REQUEST_INVALID", "Invalid request length.")
        total = 0

        async def guarded_receive():
            nonlocal total
            message = await receive()
            total += len(message.get("body", b""))
            if total > max_body:
                raise Problem(413, "PAYLOAD_TOO_LARGE", "The request exceeds 30 MB.")
            return message

        await self.app(scope, guarded_receive, guarded_send)
