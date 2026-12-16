"""Tests for common.redaction."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import anthropic
import httpx
import openai
import pydantic

from common.redaction import describe_error, format_exception


def _bad_request(
    message: str, api_message: str = "Unsupported value"
) -> openai.BadRequestError:
    response = MagicMock(status_code=400, headers={})
    return openai.BadRequestError(
        message=message,
        response=response,
        body={
            "message": api_message,
            "type": "invalid_request_error",
            "code": "invalid_value",
            "param": "temperature",
        },
    )


def _anthropic_status_error(cls, status: int, api_message: str):
    response = MagicMock(status_code=status, headers={})
    body = {
        "type": "error",
        "error": {"type": "invalid_request_error", "message": api_message},
    }
    return cls("SENTINEL " + api_message, response=response, body=body)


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

    def test_a_rejected_request_gives_the_api_error_type_and_message(self):
        error = _anthropic_status_error(
            anthropic.BadRequestError, 400, "The compiled grammar is too large"
        )

        described = describe_error(error)

        assert "type=invalid_request_error" in described
        assert "The compiled grammar is too large" in described
        assert "SENTINEL" not in described

    def test_openai_rejection_gives_its_api_message_not_the_exception_text(self):
        described = describe_error(_bad_request("SENTINEL", "Unsupported value"))

        assert "Unsupported value" in described
        assert "type=invalid_request_error" in described
        assert "SENTINEL" not in described

    def test_a_long_api_message_is_cut_to_300_characters(self):
        error = _anthropic_status_error(anthropic.BadRequestError, 400, "x" * 1000)

        assert "x" * 300 in describe_error(error)
        assert "x" * 301 not in describe_error(error)

    def test_an_openai_key_rejection_logs_no_message(self):
        error = openai.AuthenticationError(
            message="Incorrect API key provided",
            response=MagicMock(status_code=401, headers={}),
            body={
                "message": "Incorrect API key provided: sk-proj-****abcd.",
                "type": "invalid_request_error",
                "code": "invalid_api_key",
            },
        )

        described = describe_error(error)

        assert "status=401" in described
        assert "abcd" not in described
        assert "message=" not in described

    def test_an_anthropic_permission_refusal_logs_no_message(self):
        error = _anthropic_status_error(
            anthropic.PermissionDeniedError, 403, "key sk-ant-api03-abcdefghijklmnop"
        )

        described = describe_error(error)

        assert "status=403" in described
        assert "abcdefgh" not in described

    def test_a_key_quoted_in_a_rejection_is_masked(self):
        error = _anthropic_status_error(
            anthropic.BadRequestError,
            400,
            "bad header sk-ant-api03-AbCdEf123456_xyz and token "
            "Zx9Qw8Er7Ty6Ui5Op4As3Df2Gh1Jk0Lz in request",
        )

        described = describe_error(error)

        assert "bad header" in described
        assert "AbCdEf123456" not in described
        assert "Zx9Qw8Er7Ty6Ui5Op4As3Df2Gh1Jk0Lz" not in described

    def test_a_server_error_keeps_its_api_message_out(self):
        error = _anthropic_status_error(anthropic.InternalServerError, 500, "upstream")

        assert "upstream" not in describe_error(error)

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
