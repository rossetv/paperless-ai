"""Provider error builders for the LLM-calling tests."""

from __future__ import annotations

from unittest.mock import MagicMock

import openai


def make_api_error(message: str = "server error") -> openai.APIError:
    """Return a bare ``openai.APIError``, the base of the openai error tree."""
    return openai.APIError(message=message, request=MagicMock(), body=None)


def make_internal_server_error() -> openai.InternalServerError:
    """Return a retryable 5xx ``openai.InternalServerError`` for tests."""
    response = MagicMock()
    response.status_code = 500
    response.headers = {}
    return openai.InternalServerError(message="boom", response=response, body=None)


def make_authentication_error() -> openai.AuthenticationError:
    """Return a non-retryable 401 ``openai.AuthenticationError`` (a bad API key)."""
    response = MagicMock()
    response.status_code = 401
    response.headers = {}
    return openai.AuthenticationError(
        message="Incorrect API key provided", response=response, body=None
    )
