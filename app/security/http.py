"""Request filtering (Host, Origin, body size) and response security headers."""

import re
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import config

# Name or bracketed IPv6 literal with an optional port: userinfo, paths and spaces never match.
HOST_HEADER = re.compile(r"(\[[0-9A-Fa-f:]+\]|[A-Za-z0-9.-]+)(:[0-9]{1,5})?")
# 10 MB file plus multipart framing.
MAX_BODY_BYTES = 11 * 1024 * 1024

SECURITY_HEADERS = {
    # style-src keeps 'unsafe-inline' because the charts and account colours use style attributes.
    "Content-Security-Policy": (
        "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _netloc(origin: str) -> str | None:
    try:
        return urlsplit(origin).netloc.lower()
    except ValueError:
        return None


class _BodyTooLarge(Exception):
    pass


class SecurityMiddleware:
    """ASGI middleware for host, origin, body size and security header checks."""
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        rejected = self._reject(scope["method"], headers)

        async def send_secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                present = {k.lower() for k, _ in message["headers"]}
                message["headers"] = list(message["headers"]) + [
                    (k.lower().encode(), v.encode())
                    for k, v in SECURITY_HEADERS.items()
                    if k.lower().encode() not in present
                ]
            await send(message)

        if rejected:
            status, detail = rejected
            return await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send_secured)

        received = 0
        too_large = False

        async def limited_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY_BYTES:
                too_large = True
                raise _BodyTooLarge
            return message

        started = False

        async def tracked_send(message: Message) -> None:
            nonlocal started
            # FastAPI turns a failing body read into a generic 400; report the real cause instead.
            if too_large and not started:
                return
            started = started or message["type"] == "http.response.start"
            await send_secured(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _BodyTooLarge:
            pass
        if too_large and not started:
            response = JSONResponse({"detail": "Richiesta troppo grande"}, status_code=413)
            await response(scope, receive, send_secured)

    @staticmethod
    def _reject(method: str, headers: dict[str, str]) -> tuple[int, str] | None:
        host = headers.get("host", "")
        # Host allowlist blocks DNS rebinding against a loopback-bound server.
        match = HOST_HEADER.fullmatch(host)
        if not match or match[1].strip("[]").lower() not in config.allowed_hosts():
            return 400, "Host non consentito"
        if method not in {"GET", "HEAD", "OPTIONS"}:
            origin = headers.get("origin")
            if origin and _netloc(origin) != host.lower():
                return 403, "Cross-origin change forbidden"
            if headers.get("sec-fetch-site") == "cross-site":
                return 403, "Cross-origin change forbidden"
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            return 413, "Richiesta troppo grande"
        return None
