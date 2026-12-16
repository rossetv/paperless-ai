"""Describe and format exceptions for logs without their messages.

Provider and HTTP-client error messages can echo request content (document
text, prompts, search queries, URLs with query strings), so logs carry the
error's class, status and provider code instead. A provider's 4xx keeps the
API's own error type and message (cut short): it says why a request was
refused, and it is the API's text, not the request's.
"""

from __future__ import annotations

import re
import traceback
from types import TracebackType

# Exceptions from these packages may quote request or response content.
_REDACTED_PACKAGES = frozenset(
    {"openai", "anthropic", "httpx", "httpx2", "pydantic", "pydantic_core"}
)

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]

_API_MESSAGE_LIMIT = 300

# A rejected key is quoted back in part ("sk-proj-****abcd"), so these carry
# no message at all.
_KEY_REJECTION_STATUSES = frozenset({401, 403})

# Anything shaped like a key or token: an sk-/pk-/rk- prefix, a bearer value,
# or a long run of word characters holding a digit.
_KEY_LIKE = re.compile(
    r"\b(?:sk|pk|rk)-[\w*.\-]+"
    r"|(?i:bearer)\s+\S+"
    r"|\b(?=[\w\-]*\d)[\w\-]{24,}"
)


def describe_error(exc: BaseException) -> str:
    """Class name plus HTTP status, provider ``code`` and ``param`` when present.

    Never includes the exception's message. On a 4xx other than 401 and 403
    it adds the error type and message from the provider's response body,
    anything key-like masked and the message cut to 300 characters.
    """
    parts = [type(exc).__name__]
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    if isinstance(status, int):
        parts.append(f"status={status}")
    for attr in ("code", "param"):
        value = getattr(exc, attr, None)
        if isinstance(value, str | int) and not isinstance(value, bool):
            parts.append(f"{attr}={value}")
    if (
        isinstance(status, int)
        and 400 <= status < 500
        and status not in _KEY_REJECTION_STATUSES
    ):
        parts.extend(_api_error(getattr(exc, "body", None)))
    return " ".join(parts)


def _api_error(body: object) -> list[str]:
    """``type=`` and ``message=`` from an OpenAI or Claude error body."""
    if not isinstance(body, dict):
        return []
    # Claude nests the error under "error"; the OpenAI SDK hands over the inner one.
    error = body.get("error")
    fields = error if isinstance(error, dict) else body
    parts = []
    kind = fields.get("type")
    if isinstance(kind, str):
        parts.append(f"type={kind}")
    message = fields.get("message")
    if isinstance(message, str) and message.strip():
        text = _KEY_LIKE.sub("[redacted]", " ".join(message.split()))
        text = text[:_API_MESSAGE_LIMIT]
        parts.append(f'message="{text}"')
    return parts


def _is_redacted(exc: BaseException) -> bool:
    return type(exc).__module__.split(".", 1)[0] in _REDACTED_PACKAGES


def _exception_lines(exc: BaseException) -> list[str]:
    if _is_redacted(exc):
        cls = type(exc)
        return [f"{cls.__module__}.{cls.__qualname__}: {describe_error(exc)}\n"]
    return traceback.format_exception_only(exc)


def format_exception(exc_info: ExcInfo) -> str:
    """Render a traceback like :func:`traceback.format_exception`.

    Frames are kept; the message of every openai, httpx or pydantic exception
    in the ``__cause__`` / ``__context__`` chain, and in exception groups, is replaced by
    :func:`describe_error`. No local variables are rendered.
    """
    lines: list[str] = []
    seen: set[int] = set()

    def render(exc: BaseException, tb: TracebackType | None) -> None:
        seen.add(id(exc))
        cause = exc.__cause__
        context = exc.__context__
        if cause is not None and id(cause) not in seen:
            render(cause, cause.__traceback__)
            lines.append(
                "\nThe above exception was the direct cause of the "
                "following exception:\n\n"
            )
        elif (
            context is not None
            and not exc.__suppress_context__
            and id(context) not in seen
        ):
            render(context, context.__traceback__)
            lines.append(
                "\nDuring handling of the above exception, another "
                "exception occurred:\n\n"
            )
        if tb is not None:
            lines.append("Traceback (most recent call last):\n")
            lines.extend(traceback.format_tb(tb))
        lines.extend(_exception_lines(exc))
        if isinstance(exc, BaseExceptionGroup):
            total = len(exc.exceptions)
            for number, member in enumerate(exc.exceptions, start=1):
                if id(member) not in seen:
                    lines.append(f"\nSub-exception {number} of {total}:\n\n")
                    render(member, member.__traceback__)

    render(exc_info[1], exc_info[2])
    return "".join(lines).rstrip("\n")
