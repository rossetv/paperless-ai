"""Structlog and stdlib logging configuration (console or JSON output)."""

from __future__ import annotations

import logging
import sys
from typing import TextIO

import structlog
from structlog.types import ExcInfo, Processor

from .config import Settings
from .redaction import format_exception

# Libraries that log request details or every streamed chunk below WARNING.
_QUIET_LOGGERS = ("httpx", "httpx2", "sse_starlette", "mcp")


def _console_exception_formatter(sio: TextIO, exc_info: ExcInfo) -> None:
    # Explicit so structlog never falls back to rich, which prints local variables.
    sio.write("\n" + format_exception(exc_info))


class _AccessLogQueryFilter(logging.Filter):
    """Drop the query string from uvicorn access lines; search queries live there.

    uvicorn logs ``(client, method, path_with_query, http_version, status)``.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = (*args[:2], args[2].split("?", 1)[0], *args[3:])
        return True


_access_log_filter = _AccessLogQueryFilter()


def configure_logging(settings: Settings) -> None:
    """Route structlog and stdlib logging through one formatter on stdout.

    Call once at daemon startup, before any log output.
    """
    # Records from plain stdlib loggers (uvicorn, libraries) skip structlog's chain.
    foreign_pre_chain: list[Processor] = [
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
    ]

    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        # Must be the last processor in the chain.
        structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
    ]

    structlog.configure(
        processors=shared_processors,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    if settings.LOG_FORMAT == "json":
        formatter = structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=foreign_pre_chain,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.ExceptionRenderer(format_exception),
                structlog.processors.JSONRenderer(),
            ],
        )
    else:  # console
        formatter = structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=foreign_pre_chain,
            processor=structlog.dev.ConsoleRenderer(
                colors=True, exception_formatter=_console_exception_formatter
            ),
        )

    # Clear existing handlers so a repeated call does not duplicate every line.
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    root_logger.addHandler(handler)
    root_logger.setLevel(settings.LOG_LEVEL)

    for logger_name in _QUIET_LOGGERS:
        logging.getLogger(logger_name).setLevel(logging.WARNING)
    for logger_name in (
        "openai",
        "openai._base_client",
        "anthropic",
        "anthropic._base_client",
    ):
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.setLevel(logging.WARNING)
        logger.propagate = True

    # A logger's filters survive uvicorn's own dictConfig of its loggers.
    access_logger = logging.getLogger("uvicorn.access")
    if _access_log_filter not in access_logger.filters:
        access_logger.addFilter(_access_log_filter)
