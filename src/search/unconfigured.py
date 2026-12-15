"""Serve setup before the server is configured.

A first start with no Paperless token or LLM key still serves the SPA, setup,
sign-in and Settings. Only what needs those secrets is refused, with a 503 that
names them: search and ``/mcp`` by :class:`UnconfiguredMiddleware`, any other
route that builds the search core by the :class:`NotConfiguredError` handler.
``/api/healthz`` answers 200 ``unconfigured``, so a container healthcheck
stays healthy while the setup wizard is served.
"""

from __future__ import annotations

from collections.abc import Sequence

import anyio.to_thread
import structlog
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from common.config import (
    UNCONFIGURED_PLACEHOLDER,
    NotConfiguredError,
    Settings,
    current_settings_or_placeholder,
)

log = structlog.get_logger(__name__)

# Paperless token first, as the settings loader lists them.
_REQUIRED_SECRETS = ("PAPERLESS_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")

UNCONFIGURED_DETAIL = "Paperless AI is not configured yet"


def placeholder_secrets(settings: Settings) -> list[str]:
    """Return the required secrets *settings* holds only a placeholder for."""
    return [
        key
        for key in _REQUIRED_SECRETS
        if getattr(settings, key, None) == UNCONFIGURED_PLACEHOLDER
    ]


def unconfigured_response(missing: Sequence[str]) -> JSONResponse:
    """The 503 for a request that needs the secrets named in *missing*."""
    return JSONResponse(
        status_code=503,
        content={
            "detail": UNCONFIGURED_DETAIL,
            "code": "unconfigured",
            "missing": list(missing),
        },
    )


def register_not_configured_handler(app: FastAPI) -> None:
    """Answer a :class:`NotConfiguredError` escaping a route with the 503."""

    @app.exception_handler(NotConfiguredError)
    async def _not_configured(  # noqa: RUF029 — FastAPI handlers are async
        request: Request,
        exc: NotConfiguredError,
    ) -> JSONResponse:
        log.info("search.not_configured", path=request.url.path)
        return unconfigured_response(exc.missing)


def _is_gated(path: str) -> bool:
    return any(path == p or path.startswith(f"{p}/") for p in ("/api/search", "/mcp"))


class UnconfiguredMiddleware:
    """Refuse search and ``/mcp`` while required secrets are unset.

    Installed only when the server starts unconfigured. Each gated request
    re-reads the live settings, so the first one after a Settings save goes
    through; from then on the middleware passes everything without a read.
    """

    def __init__(self, app: ASGIApp, *, app_db_path: str) -> None:
        self.app = app
        self._app_db_path = app_db_path
        self._active = True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        healthz = path == "/api/healthz"
        if (
            not self._active
            or scope["type"] != "http"
            or not (healthz or _is_gated(path))
        ):
            await self.app(scope, receive, send)
            return

        try:
            _, missing = await anyio.to_thread.run_sync(
                current_settings_or_placeholder, self._app_db_path
            )
        except ValueError:
            # Another configuration error: the route reports it as it always has.
            await self.app(scope, receive, send)
            return
        if not missing:
            self._active = False
            log.info("search.configured")
            await self.app(scope, receive, send)
            return

        response = (
            JSONResponse({"status": "unconfigured", "missing": missing})
            if healthz
            else unconfigured_response(missing)
        )
        await response(scope, receive, send)
