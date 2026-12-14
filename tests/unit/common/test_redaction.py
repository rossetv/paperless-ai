"""Tests for common.redaction."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import anthropic
import httpx
import openai
import pydantic

from common.redaction import describe_error, format_exception


def _bad_request(message: str) -> openai.BadRequestError:
    response = MagicMock(status_code=400, headers={})
    return openai.BadRequestError(
        message=message,
        response=response,
        body={"message": message, "code": "invalid_value", "param": "temperature"},
    )


def _status_error(url: str) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", url)
    response = httpx.Response(404, request=request)
    return httpx.HTTPStatusError(f"404 for {url}", request=request, response=response)


class TestDescribeError:
    def test_openai_error_gives_class_status_code_and_param_without_message(self):
        described = describe_error(_bad_request("SENTINEL document text"))

        assert "SENTINEL" not in described
        assert "BadRequestError" in described
        assert "status=400" in described
        assert "code=invalid_value" in described
        assert "param=temperature" in described

    def test_httpx_status_error_gives_status_without_url(self):
        described = describe_error(_status_error("https://p/api/?query=SENTINEL"))

        assert "SENTINEL" not in described
        assert "HTTPStatusError" in described
        assert "status=404" in described

    def test_anthropic_error_gives_class_and_status_without_message(self):
        error = anthropic.AuthenticationError(
            "SENTINEL document text",
            response=MagicMock(status_code=401, headers={}),
            body=None,
        )

        described = describe_error(error)

        assert "SENTINEL" not in described
        assert "AuthenticationError" in described
        assert "status=401" in described

    def test_anthropic_error_message_is_replaced_in_a_formatted_traceback(self):
        try:
            raise anthropic.APIConnectionError(
                message="SENTINEL " + "prompt", request=MagicMock()
            )
        except anthropic.APIConnectionError:
            text = format_exception(sys.exc_info())  # type: ignore[arg-type]

        assert "SENTINEL" not in text
        assert "APIConnectionError" in text

    def test_plain_exception_gives_only_its_class(self):
        assert describe_error(ValueError("SENTINEL")) == "ValueError"


# Built so the traceback's source lines do not contain it.
_SECRET = "SENT" + "INEL"


def _raise_chain(secret: str) -> None:
    try:
        try:
            pydantic.TypeAdapter(int).validate_python(secret)
        except pydantic.ValidationError as invalid:
            raise _status_error(f"https://p/api/?query={secret}") from invalid
    except httpx.HTTPStatusError:
        raise _bad_request(secret)  # noqa: B904 - an implicit context is the point


def _formatted_chain() -> str:
    try:
        _raise_chain(_SECRET)
    except openai.BadRequestError:
        exc_info = sys.exc_info()
    return format_exception(exc_info)  # type: ignore[arg-type]


class TestFormatException:
    def test_messages_of_every_chained_library_error_are_replaced(self):
        text = _formatted_chain()

        assert "SENTINEL" not in text
        assert "status=404" in text
        assert "code=invalid_value" in text
        assert "ValidationError" in text

    def test_frames_and_chain_separators_are_kept(self):
        text = _formatted_chain()

        assert "_raise_chain" in text
        assert "direct cause" in text
        assert "During handling" in text

    def test_other_exceptions_keep_their_message(self):
        try:
            raise RuntimeError("plain failure")
        except RuntimeError:
            text = format_exception(sys.exc_info())  # type: ignore[arg-type]

        assert "RuntimeError: plain failure" in text


class TestExceptionGroups:
    def test_members_are_rendered_and_their_library_messages_replaced(self):
        try:
            raise ExceptionGroup(
                "grp", [_bad_request(_SECRET), _status_error(f"https://p/?q={_SECRET}")]
            )
        except ExceptionGroup:
            text = format_exception(sys.exc_info())  # type: ignore[arg-type]

        assert "SENTINEL" not in text
        assert "BadRequestError" in text
        assert "HTTPStatusError" in text
        assert "status=404" in text
