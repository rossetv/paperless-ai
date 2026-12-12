"""Tests for common.logging_config."""

from __future__ import annotations

import json
import logging
import logging.config
from unittest.mock import MagicMock

import openai
import structlog
import pytest
import uvicorn.config

from common.logging_config import configure_logging


def _make_settings(log_format: str = "console", log_level: str = "INFO") -> MagicMock:
    s = MagicMock()
    s.LOG_FORMAT = log_format
    s.LOG_LEVEL = log_level
    return s


@pytest.fixture(autouse=True)
def _clean_root_logger():
    """Remove handlers added during tests so they don't leak."""
    root = logging.getLogger()
    original_handlers = root.handlers[:]
    original_level = root.level
    original_structlog_config = structlog.get_config()
    uvicorn_loggers = [
        logging.getLogger(n) for n in ("uvicorn", "uvicorn.error", "uvicorn.access")
    ]
    original_uvicorn = [
        (lg.handlers[:], lg.filters[:], lg.propagate) for lg in uvicorn_loggers
    ]
    yield
    root.handlers = original_handlers
    root.level = original_level
    structlog.configure(**original_structlog_config)
    for lg, state in zip(uvicorn_loggers, original_uvicorn, strict=True):
        lg.handlers, lg.filters, lg.propagate = state


class TestConsoleFormat:
    def test_uses_console_renderer(self):
        settings = _make_settings(log_format="console")
        configure_logging(settings)

        root = logging.getLogger()
        handler = root.handlers[-1]
        formatter = handler.formatter
        assert isinstance(formatter, structlog.stdlib.ProcessorFormatter)
        assert isinstance(formatter.processors[-1], structlog.dev.ConsoleRenderer)


class TestJsonFormat:
    def test_uses_json_renderer(self):
        settings = _make_settings(log_format="json")
        configure_logging(settings)

        root = logging.getLogger()
        handler = root.handlers[-1]
        formatter = handler.formatter
        assert isinstance(formatter, structlog.stdlib.ProcessorFormatter)
        assert isinstance(formatter.processors[-1], structlog.processors.JSONRenderer)


class TestForeignRecords:
    """Records from plain stdlib loggers carry level, logger name and timestamp."""

    def _emit(self, log_format, capsys):
        configure_logging(_make_settings(log_format=log_format))
        logging.getLogger("uvicorn.error").error("boom")
        return capsys.readouterr().out

    def test_json_record_has_level_logger_and_timestamp(self, capsys):
        payload = json.loads(self._emit("json", capsys))
        assert payload["level"] == "error"
        assert payload["logger"] == "uvicorn.error"
        assert "timestamp" in payload

    def test_console_record_shows_level_and_logger(self, capsys):
        out = self._emit("console", capsys)
        assert "error" in out
        assert "uvicorn.error" in out


class TestLogLevel:
    def test_log_level_set_to_debug(self):
        settings = _make_settings(log_level="DEBUG")
        configure_logging(settings)
        assert logging.getLogger().level == logging.DEBUG

    def test_log_level_set_to_warning(self):
        settings = _make_settings(log_level="WARNING")
        configure_logging(settings)
        assert logging.getLogger().level == logging.WARNING

    def test_log_level_set_to_info(self):
        settings = _make_settings(log_level="INFO")
        configure_logging(settings)
        assert logging.getLogger().level == logging.INFO


class TestThirdPartyLoggers:
    @pytest.mark.parametrize("name", ["httpx", "httpx2", "sse_starlette", "mcp"])
    def test_http_client_loggers_set_to_warning(self, name):
        settings = _make_settings()
        configure_logging(settings)
        assert logging.getLogger(name).level == logging.WARNING

    def test_openai_logger_set_to_warning(self):
        settings = _make_settings()
        configure_logging(settings)
        assert logging.getLogger("openai").level == logging.WARNING

    def test_openai_base_client_logger_set_to_warning(self):
        settings = _make_settings()
        configure_logging(settings)
        assert logging.getLogger("openai._base_client").level == logging.WARNING

    def test_openai_logger_handlers_cleared(self):
        settings = _make_settings()
        configure_logging(settings)
        assert logging.getLogger("openai").handlers == []

    def test_openai_logger_propagates(self):
        settings = _make_settings()
        configure_logging(settings)
        assert logging.getLogger("openai").propagate is True


def _fail_with_provider_error() -> None:
    planted_local = "SENTINEL-LOCAL"  # noqa: F841 - must never be rendered
    raise openai.BadRequestError(
        message="SENTINEL-MESSAGE",
        response=MagicMock(status_code=400, headers={}),
        body={"code": "invalid_value", "param": "temperature"},
    )


class TestExceptionRendering:
    @pytest.mark.parametrize("log_format", ["console", "json"])
    def test_traceback_keeps_frames_but_not_messages_or_locals(
        self, log_format, capsys
    ):
        configure_logging(_make_settings(log_format=log_format))

        try:
            _fail_with_provider_error()
        except openai.BadRequestError:
            structlog.get_logger("test").exception("llm.call_failed")

        out = capsys.readouterr().out
        assert "llm.call_failed" in out
        assert "_fail_with_provider_error" in out
        assert "status=400" in out
        assert "SENTINEL" not in out


class TestAccessLogQueryFilter:
    def test_query_string_is_dropped_from_uvicorn_access_lines(self, capsys):
        configure_logging(_make_settings())
        # uvicorn applies its own logging config after the app's at startup.
        logging.config.dictConfig(uvicorn.config.LOGGING_CONFIG)

        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            "10.0.0.1:5000",
            "GET",
            "/api/documents?query=SENTINEL",
            "1.1",
            200,
        )

        out = capsys.readouterr().out
        assert "GET /api/documents HTTP/1.1" in out
        assert "200" in out
        assert "SENTINEL" not in out


class TestUvicornErrorLogger:
    def test_library_exception_message_is_redacted_on_the_uvicorn_error_logger(
        self, capsys
    ):
        from unittest.mock import patch

        from search.api import main

        secret = "SENT" + "INEL"
        # A fresh process: uvicorn's loggers carry no configuration yet.
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            fresh = logging.getLogger(name)
            fresh.handlers.clear()
            fresh.propagate = True
        settings = _make_settings()
        settings.SEARCH_SERVER_HOST = "127.0.0.1"
        settings.SEARCH_SERVER_PORT = 8000
        settings.SEARCH_FORWARDED_ALLOW_IPS = "127.0.0.1"
        settings.SEARCH_TLS_CERT_FILE = None
        settings.SEARCH_TLS_KEY_FILE = None
        with (
            patch("common.bootstrap.bootstrap_process", return_value=settings),
            patch("search.api.create_app"),
            patch("search.api.uvicorn.run") as run,
        ):
            main()
        configure_logging(settings)
        # What uvicorn does at startup with the config the app hands it.
        uvicorn.Config(
            app=None,
            log_config=run.call_args.kwargs.get(
                "log_config", uvicorn.config.LOGGING_CONFIG
            ),
        ).configure_logging()

        try:
            raise openai.BadRequestError(
                message=secret,
                response=MagicMock(status_code=400, headers={}),
                body=None,
            )
        except openai.BadRequestError:
            logging.getLogger("uvicorn.error").exception(
                "Exception in ASGI application"
            )

        out = capsys.readouterr().out
        assert "BadRequestError" in out
        assert secret not in out
