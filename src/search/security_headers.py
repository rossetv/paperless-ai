"""ASGI middleware that adds security headers to every response.

Defence in depth for the API, the MCP mount, and the SPA alike. The CSP is
written against the built ``web/dist/index.html`` so it never blanks the app:

- ``default-src 'self'`` — same-origin by default; the app fetches only its own
  ``/api`` and ``/assets`` paths.
- ``script-src 'self'`` — the hashed bundle is same-origin and ``index.html``
  carries no inline script, so injected markup cannot run script. The bundle
  has no ``eval``, so ``'unsafe-eval'`` is withheld.
- ``style-src 'self' 'unsafe-inline'`` — the runtime injects ``<style>``
  elements and sets ``style`` attributes, so the app renders unstyled without it.
- ``img-src 'self' data:`` — same-origin images plus ``data:`` URIs for any
  runtime-generated/inlined icons.
- ``font-src 'self'`` — any font files are served from ``/assets`` (same
  origin); no external font CDN is used.
- ``connect-src 'self'`` — ``fetch`` / NDJSON streams target same-origin
  ``/api`` only.
- ``frame-ancestors 'none'`` — the app is never framed (``X-Frame-Options:
  DENY`` covers older browsers). The PDF proxy is the exception: the document
  viewer frames it same-origin, so every answer on that path, an error
  included, gets ``frame-ancestors 'self'`` and ``SAMEORIGIN`` instead;
  otherwise a failed PDF would be blocked and leave the viewer blank.
- ``base-uri 'self'`` and ``object-src 'none'`` — block ``<base>`` hijacking and
  plugin embedding; the SPA uses neither.
"""

from __future__ import annotations

import re

from starlette.types import ASGIApp, Message, Receive, Scope, Send


def _content_security_policy(frame_ancestors: str) -> bytes:
    # Enforcing, not Report-Only.
    return "; ".join(
        (
            "default-src 'self'",
            "script-src 'self'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data:",
            "font-src 'self'",
            "connect-src 'self'",
            f"frame-ancestors {frame_ancestors}",
            "base-uri 'self'",
            "object-src 'none'",
        )
    ).encode("ascii")


def _security_headers(
    frame_options: bytes, frame_ancestors: str
) -> tuple[tuple[bytes, bytes], ...]:
    # HSTS is sent unconditionally: deployment is HTTPS behind a proxy, and
    # browsers ignore it on a plain-HTTP response such as a local development hit.
    return (
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", frame_options),
        (b"referrer-policy", b"strict-origin-when-cross-origin"),
        (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
        (b"content-security-policy", _content_security_policy(frame_ancestors)),
    )


_SECURITY_HEADERS = _security_headers(b"DENY", "'none'")
_FRAMEABLE_SECURITY_HEADERS = _security_headers(b"SAMEORIGIN", "'self'")
_FRAMEABLE_PATH = re.compile(r"/api/documents/[^/]+/pdf")


class SecurityHeadersMiddleware:
    """ASGI middleware that adds the security headers to every HTTP response.

    A header the handler already set is left alone. On the PDF proxy's path
    the defaults permit same-origin framing.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        defaults = (
            _FRAMEABLE_SECURITY_HEADERS
            if _FRAMEABLE_PATH.fullmatch(scope["path"])
            else _SECURITY_HEADERS
        )

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {name.lower() for name, _ in headers}
                for name, value in defaults:
                    if name not in present:
                        headers.append((name, value))
            await send(message)

        await self._app(scope, receive, send_with_headers)
