"""Run an OpenAI chat-completions request on Anthropic's Messages API.

Callers build requests in OpenAI form; :func:`create_chat_completion` translates
one into a Messages call and returns an OpenAI :class:`ChatCompletion`, so the
code that reads ``choices[0].message.content`` and ``usage`` works unchanged.
OpenAI-only parameters that do not change the result (``temperature``,
``service_tier``, ``prompt_cache_key`` and the like) are dropped; any other
unknown argument raises.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal

import anthropic
import httpx2
from openai.types.chat import ChatCompletion, ChatCompletionMessage
from openai.types.chat.chat_completion import Choice
from openai.types.completion_usage import (
    CompletionTokensDetails,
    CompletionUsage,
    PromptTokensDetails,
)

from .tls import openai_ssl_context

# Outages worth retrying: 429, 5xx (529 overloaded included), connection
# failures and timeouts (APITimeoutError subclasses APIConnectionError).
RETRYABLE_ANTHROPIC_EXCEPTIONS: tuple[type[anthropic.APIError], ...] = (
    anthropic.APIConnectionError,
    anthropic.RateLimitError,
    anthropic.InternalServerError,
    anthropic.RequestTimeoutError,
)

# OpenAI parameters with no Messages API form that are safe to drop. Anything
# else (stream, tools, n, stop) would change the result, so it is refused.
_DROPPED_OPENAI_PARAMS = frozenset(
    {
        "temperature",
        "top_p",
        "seed",
        "user",
        "service_tier",
        "prompt_cache_key",
        "verbosity",
    }
)

_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Used when the caller sets no token limit.
_DEFAULT_MAX_TOKENS = 16_000
# Thinking spends from max_tokens: a 300-token cap at max effort was used up
# before any answer, so a thinking request gets this much on top of the cap.
_THINKING_HEADROOM_TOKENS = 16_000

_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})

# What turns thinking off, for the models that allow it. Opus 5.5 and Fable
# reject it (and Opus 5's disabled mode misbehaves), so they run at low effort.
_THINKING_OFF: dict[str, dict[str, str]] = {
    "claude-sonnet-5-5": {"type": "between_tools"},
    "claude-sonnet-5": {"type": "disabled"},
    "claude-haiku-5-5": {"type": "disabled"},
}

# Models that take the server's default refusal fallback.
_DEFAULT_FALLBACK_MODELS = (
    "claude-sonnet-5-5",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-fable-5-1",
    "claude-fable-5-2",
)
# Sonnet 5.5's default fallback, Sonnet 5, rejects ``between_tools``.
_SONNET_5_5_THINKING_OFF_FALLBACKS = [
    {"model": "claude-sonnet-5", "thinking": {"type": "disabled"}}
]

# Prefixes of models that reject ``output_config.effort`` (``-4-2`` catches the
# dated Claude 4.0 ids such as ``claude-opus-4-20250514``).
_NO_EFFORT_PREFIXES = (
    "claude-3",
    "claude-haiku-4-5",
    "claude-sonnet-4-5",
    "claude-sonnet-4-0",
    "claude-sonnet-4-2",
    "claude-opus-4-0",
    "claude-opus-4-1",
    "claude-opus-4-2",
)

_DATA_URI = re.compile(r"data:([^;,]+);base64,(.*)", re.DOTALL)


class ModelRefusal(Exception):
    """The model (and any server-side fallback) declined the request.

    *category* is the API's ``stop_details.category``, ``None`` when unnamed.
    """

    def __init__(self, model: str, category: str | None) -> None:
        super().__init__(
            f"{model} declined the request (category: {category or 'unspecified'})"
        )
        self.model = model
        self.category = category


def is_credit_exhausted(exc: BaseException) -> bool:
    """Whether *exc* says the account is out of credit (waiting will not help)."""
    if not isinstance(exc, anthropic.APIStatusError):
        return False
    if isinstance(exc, anthropic.PaymentRequiredError) or exc.type == "billing_error":
        return True
    message = (exc.api_message or exc.message or "").lower()
    return exc.status_code == 400 and "credit balance" in message


def build_anthropic_client(api_key: str, *, timeout: float) -> anthropic.Anthropic:
    """Build an Anthropic client on its own TLS 1.3 httpx2 client.

    ``trust_env=False`` ignores proxy env vars, as the OpenAI clients do. SDK
    retries are off because the caller retries and logs each attempt itself.
    ``client.close()`` also closes the httpx2 client.
    """
    http_client = httpx2.Client(
        trust_env=False, verify=openai_ssl_context(trust_env=False)
    )
    return anthropic.Anthropic(
        api_key=api_key, http_client=http_client, timeout=timeout, max_retries=0
    )


def create_chat_completion(
    client: anthropic.Anthropic,
    *,
    model: str,
    messages: Sequence[Mapping[str, Any]],
    reasoning_effort: str | None = None,
    response_format: Mapping[str, Any] | None = None,
    max_completion_tokens: int | None = None,
    max_tokens: int | None = None,
    timeout: float | None = None,
    **openai_only: object,
) -> ChatCompletion:
    """Send one OpenAI-shaped chat request to Claude and return it OpenAI-shaped.

    Raises:
        ModelRefusal: the final stop reason is ``refusal``.
        TypeError: an argument is neither supported nor a droppable OpenAI one.
        ValueError: a message or effort value has no Messages API form.
        anthropic.APIError: the API call failed.
    """
    unsupported = sorted(set(openai_only) - _DROPPED_OPENAI_PARAMS)
    if unsupported:
        raise TypeError(f"Unsupported chat completion arguments: {unsupported}")
    system, chat = _translate_messages(messages)
    params: dict[str, Any] = {"model": model, "messages": chat}
    if system:
        system[-1]["cache_control"] = {"type": "ephemeral"}
        params["system"] = system

    output_config: dict[str, Any] = {}
    if response_format and response_format.get("type") == "json_schema":
        schema = response_format["json_schema"]["schema"]
        output_config["format"] = {"type": "json_schema", "schema": schema}

    thinking_off = False
    takes_effort = not model.startswith(_NO_EFFORT_PREFIXES)
    if reasoning_effort is not None and takes_effort:
        if reasoning_effort == "none":
            output_config["effort"] = "low"
            off_form = _THINKING_OFF.get(_base_id(model))
            if off_form is not None:
                params["thinking"] = off_form
                thinking_off = True
        elif reasoning_effort in _EFFORTS:
            output_config["effort"] = reasoning_effort
        else:
            raise ValueError(f"Unsupported reasoning effort {reasoning_effort!r}")
    if output_config:
        params["output_config"] = output_config

    requested = max_completion_tokens or max_tokens
    may_think = takes_effort and not thinking_off
    if requested is None:
        params["max_tokens"] = _DEFAULT_MAX_TOKENS
    else:
        params["max_tokens"] = requested + (
            _THINKING_HEADROOM_TOKENS if may_think else 0
        )
    # A set timeout also keeps the SDK from refusing a large non-streaming
    # max_tokens: it only does so under its own default timeout.
    if timeout is not None:
        params["timeout"] = timeout

    fallbacks = _fallbacks(model, thinking_off=thinking_off)
    if fallbacks is None:
        response: Any = client.messages.create(**params)
    else:
        response = client.beta.messages.create(
            betas=[_FALLBACK_BETA], fallbacks=fallbacks, **params
        )
    return _to_chat_completion(response)


def _base_id(model: str) -> str:
    """*model* without a trailing snapshot date such as ``-20260101``."""
    base, _, suffix = model.rpartition("-")
    return base if len(suffix) == 8 and suffix.isdigit() else model


def _fallbacks(model: str, *, thinking_off: bool) -> Any:
    family = _base_id(model)
    if family == "claude-sonnet-5-5" and thinking_off:
        return _SONNET_5_5_THINKING_OFF_FALLBACKS
    if family in _DEFAULT_FALLBACK_MODELS:
        return "default"
    return None


def _translate_messages(
    messages: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split OpenAI messages into Anthropic ``system`` blocks and chat turns."""
    system: list[dict[str, Any]] = []
    chat: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        content = message.get("content")
        if role == "system":
            if isinstance(content, str):
                system.append({"type": "text", "text": content})
            else:
                system.extend(_translate_parts(content))
        elif role in ("user", "assistant"):
            chat.append(
                {
                    "role": role,
                    "content": content
                    if isinstance(content, str)
                    else _translate_parts(content),
                }
            )
        else:
            raise ValueError(f"Unsupported message role {role!r}")
    return system, chat


def _translate_parts(parts: object) -> list[dict[str, Any]]:
    if not isinstance(parts, list):
        raise ValueError("Message content must be a string or a list of parts")
    blocks: list[dict[str, Any]] = []
    for part in parts:
        kind = part.get("type") if isinstance(part, Mapping) else None
        if kind == "text":
            block: dict[str, Any] = {"type": "text", "text": part["text"]}
            if "cache_control" in part:
                block["cache_control"] = part["cache_control"]
            blocks.append(block)
        elif kind == "image_url":
            match = _DATA_URI.fullmatch(part["image_url"]["url"])
            if match is None:
                raise ValueError("Only base64 data URI images are supported")
            blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": match.group(1),
                        "data": match.group(2),
                    },
                }
            )
        else:
            raise ValueError(f"Unsupported content part type {kind!r}")
    return blocks


def _to_chat_completion(response: Any) -> ChatCompletion:
    if response.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        raise ModelRefusal(response.model, getattr(details, "category", None))

    text = "".join(
        block.text for block in response.content if getattr(block, "type", "") == "text"
    )
    # OpenAI's only "incomplete" value is "length"; OCR falls back to the next model on it.
    finish_reason: Literal["stop", "length"] = (
        "length"
        if response.stop_reason in ("max_tokens", "model_context_window_exceeded")
        else "stop"
    )
    return ChatCompletion(
        id=response.id,
        object="chat.completion",
        created=int(time.time()),
        model=response.model,
        choices=[
            Choice(
                index=0,
                finish_reason=finish_reason,
                message=ChatCompletionMessage(role="assistant", content=text),
            )
        ],
        usage=_to_usage(response.usage),
    )


def _thinking_tokens(usage: Any) -> int:
    details = getattr(usage, "output_tokens_details", None)
    return getattr(details, "thinking_tokens", 0) or 0


def _to_usage(usage: Any) -> CompletionUsage:
    """Map Anthropic usage to OpenAI's; ``prompt_tokens`` counts every input token.

    Top-level usage covers only the attempt that produced the message, so when
    a fallback ran, ``iterations`` (one entry per attempt) is summed instead.
    Reasoning covers the final attempt only.
    """
    iterations = getattr(usage, "iterations", None) or [usage]
    fresh = sum(getattr(i, "input_tokens", 0) or 0 for i in iterations)
    read = sum(getattr(i, "cache_read_input_tokens", 0) or 0 for i in iterations)
    write = sum(getattr(i, "cache_creation_input_tokens", 0) or 0 for i in iterations)
    output = sum(getattr(i, "output_tokens", 0) or 0 for i in iterations)
    reasoning = _thinking_tokens(usage)
    prompt = fresh + read + write
    # Each attempt bills at its own model's rates, so the split is kept beside
    # the sums (which the daily token cap uses).
    attempts = [
        {
            "model": getattr(i, "model", None) or "",
            "prompt": (getattr(i, "input_tokens", 0) or 0)
            + (getattr(i, "cache_read_input_tokens", 0) or 0)
            + (getattr(i, "cache_creation_input_tokens", 0) or 0),
            "completion": getattr(i, "output_tokens", 0) or 0,
            "cache_read": getattr(i, "cache_read_input_tokens", 0) or 0,
            "cache_write": getattr(i, "cache_creation_input_tokens", 0) or 0,
        }
        for i in iterations
    ]
    # model_validate keeps the extra cache_creation_input_tokens field, which
    # OpenAI's usage model allows but does not declare.
    return CompletionUsage.model_validate(
        {
            "prompt_tokens": prompt,
            "completion_tokens": output,
            "total_tokens": prompt + output,
            "prompt_tokens_details": PromptTokensDetails(cached_tokens=read),
            "completion_tokens_details": CompletionTokensDetails(
                reasoning_tokens=reasoning
            ),
            "cache_creation_input_tokens": write,
            "attempts": attempts,
        }
    )
