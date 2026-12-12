"""ASGI middleware that refuses oversized request bodies before anything reads them.

It sits inside :class:`~search.security_headers.SecurityHeadersMiddleware` so the
413 carries the same headers as every other response, and outside routing so it
runs before authentication and body parsing, so anyone can send a body up to
the limit. The largest legitimate body is a settings update, which stays under
the general limit; its route reads the body only once the caller is known to be
an admin. Every other ``/api`` route parses its body before checking the caller,
so those get a much smaller limit, which their largest real bodies stay under.
"""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# A settings update is bounded in characters (100 values of 8192). Escaped, a character
# above U+FFFF takes 12 bytes (about 9.4 MiB if all were), but real bodies stay far below.
MAX_BODY_BYTES = 8 * 1024 * 1024
MAX_API_BODY_BYTES = 128 * 1024
_SETTINGS_PATH = "/api/settings"


def _too_large() -> JSONResponse:
    # Built per refusal: middleware further out appends to a response's raw headers in place.
    return JSONResponse(status_code=413, content={"detail": "Request body too large"})


def _limit_for(path: str, max_bytes: int) -> int:
    """The body limit for a request to *path*."""
    if path.startswith("/api/") and path != _SETTINGS_PATH:
        return min(max_bytes, MAX_API_BODY_BYTES)
    return max_bytes


class BodyLimitMiddleware:
    """Answer 413 to a request whose body exceeds its path's limit.

    The limit is *max_bytes*, or :data:`MAX_API_BODY_BYTES` if smaller for an
    ``/api`` route other than the settings update.

    A declared ``Content-Length`` over the limit is refused without calling the
    app. A body with no (or a false) length is counted as it streams, and
    reading stops once it passes the limit.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        limit = _limit_for(scope.get("path", ""), self._max_bytes)
        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    break  # the server rejects a malformed length itself
                if declared > limit:
                    await _too_large()(scope, receive, send)
                    return
                break

        received = 0
        refused = False
        response_started = False
        answered = False

        async def counting_receive() -> Message:
            nonlocal received, refused, answered
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    refused = True
                    if not response_started:
                        answered = True
                        await _too_large()(scope, receive, send)
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            # Once the 413 is out, whatever the app answers to the cut-off body is dropped.
            if not answered:
                await send(message)

        await self._app(scope, counting_receive, guarded_send)
