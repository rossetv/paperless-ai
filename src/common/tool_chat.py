"""One model turn of a tool-calling conversation, on any chat provider.

A conversation is a list of provider-neutral items:

- ``{"role": "user", "text": ...}``
- ``{"role": "assistant", "text": ..., "tool_calls": [{"id", "name",
  "arguments"}], "raw": ...}``
- ``{"role": "tool", "call_id": ..., "name": ..., "content": ...}``

``raw`` is opaque: what the provider needs back unchanged, such as Claude's
thinking blocks and their signatures. It is replayed to the provider that wrote
it and dropped for any other. :func:`run_turn` sends the conversation and
returns the model's next turn.

Claude runs on the native Messages API; OpenAI and Ollama on chat completions.
The tool choice is always left to the model: Claude's newest models and Ollama
refuse a forced one, and changing it would drop Claude's prompt cache.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal, cast

import anthropic
import openai
import structlog

from .anthropic_chat import (
    _EFFORTS,
    _NO_EFFORT_PREFIXES,
    _THINKING_HEADROOM_TOKENS,
    _THINKING_OFF,
    ModelRefusal,
    _base_id,
    _thinking_tokens,
)
from .concurrency import llm_limiter
from .config import current_settings
from .llm import (
    RETRYABLE_PROVIDER_EXCEPTIONS,
    LlmCallUsage,
    _strippable_param_for_error,
    get_chat_client,
)
from .retry import retry

log = structlog.get_logger(__name__)

# "length": the output limit was reached; "context": the context window was full.
Stop = Literal["tool", "end", "length", "context"]

# Ollama: "<model> does not support tools"; OpenAI words it as not supported.
_NO_TOOLS = re.compile(
    r"(does not|doesn't) support tools|tools? (is|are) not supported", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class ToolDef:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Usage:
    """Tokens one turn billed; ``input`` counts every input token, cached ones too."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0


@dataclass(frozen=True, slots=True)
class AssistantTurn:
    """The model's turn; ``raw`` goes into the assistant item as it is."""

    text: str
    tool_calls: list[ToolCall]
    stop: Stop
    usage: Usage
    raw: Any = field(default=None)


class ToolsUnsupported(Exception):
    """The chosen model cannot call tools."""


def run_turn(
    *,
    provider: str,
    model: str,
    effort: str | None,
    system: str,
    items: list[dict[str, Any]],
    tools: list[ToolDef],
    max_tokens: int,
    step: str,
    deadline: float | None = None,
    usage_sink: list[LlmCallUsage] | None = None,
) -> AssistantTurn:
    """Send the conversation to *model* and return its next turn.

    *effort* is a reasoning effort (``"none"`` to ``"max"``), ignored on Ollama;
    keep it the same for a whole conversation, since a change drops Claude's
    cache. *step* names the call in the log. With a *deadline* (a
    :func:`time.monotonic` time) no try runs past it. The turn's usage, priced
    per model and provider, is appended to *usage_sink* when given.

    Raises:
        ToolsUnsupported: the model cannot call tools.
        ModelRefusal: Claude declined the request.
        openai.APIError, anthropic.APIError: the call failed after retries.
    """
    sender = _Sender(provider)
    timeout: float = sender.settings.REQUEST_TIMEOUT
    if deadline is not None:
        timeout = max(min(timeout, deadline - time.monotonic()), 1.0)
    if provider == "anthropic":
        params = _anthropic_params(model, effort, system, items, tools, max_tokens)
        message = sender.create(timeout=timeout, deadline=deadline, **params)
        turn, record = _from_message(message, model)
    else:
        params = _openai_params(
            provider, model, effort, system, items, tools, max_tokens
        )
        while True:
            try:
                completion = sender.create(timeout=timeout, deadline=deadline, **params)
                break
            except openai.BadRequestError as error:
                if _NO_TOOLS.search(str(error)):
                    raise ToolsUnsupported(
                        f"The model {model} cannot use tools, so it cannot answer "
                        "here. Choose a model that supports tool calling."
                    ) from error
                # A model that rejects a tuning parameter still answers without it.
                rejected = _strippable_param_for_error(error)
                if rejected is None or rejected not in params:
                    raise
                if deadline is not None and deadline - time.monotonic() <= 0:
                    raise
                log.warning(
                    "tool_chat.param_unsupported_stripped",
                    model=model,
                    parameter=rejected,
                )
                del params[rejected]
                if deadline is not None:
                    timeout = max(min(timeout, deadline - time.monotonic()), 1.0)
        turn, record = _from_completion(completion, provider, model)
    log.info(
        "tool_chat.turn",
        step=step,
        provider=provider,
        model=record.model,
        stop=turn.stop,
        tool_calls=len(turn.tool_calls),
        input_tokens=record.prompt,
        output_tokens=record.completion,
        cache_read=record.cache_read,
    )
    if usage_sink is not None:
        usage_sink.append(record)
    return turn


class _Sender:
    """Holds the settings the retry decorator reads."""

    def __init__(self, provider: str) -> None:
        self.provider = provider
        self.settings = current_settings()

    @retry(retryable_exceptions=RETRYABLE_PROVIDER_EXCEPTIONS)
    def create(self, **params: Any) -> Any:
        client = get_chat_client(self.provider)
        with llm_limiter.acquire():
            if self.provider == "anthropic":
                return cast(anthropic.Anthropic, client).messages.create(**params)
            return cast(openai.OpenAI, client).chat.completions.create(**params)


def _anthropic_params(
    model: str,
    effort: str | None,
    system: str,
    items: list[dict[str, Any]],
    tools: list[ToolDef],
    max_tokens: int,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "model": model,
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
            }
            for tool in tools
        ],
        "system": system,
        "messages": _anthropic_messages(items),
        # One automatic breakpoint that moves forward as the conversation grows.
        "cache_control": {"type": "ephemeral"},
    }
    thinking_off = False
    takes_effort = not model.startswith(_NO_EFFORT_PREFIXES)
    if effort is not None and takes_effort:
        if effort == "none":
            params["output_config"] = {"effort": "low"}
            off_form = _THINKING_OFF.get(_base_id(model))
            if off_form is not None:
                params["thinking"] = off_form
                thinking_off = True
        elif effort in _EFFORTS:
            params["output_config"] = {"effort": effort}
        else:
            raise ValueError(f"Unsupported reasoning effort {effort!r}")
    may_think = takes_effort and not thinking_off
    params["max_tokens"] = max_tokens + (_THINKING_HEADROOM_TOKENS if may_think else 0)
    return params


def _anthropic_messages(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []

    def add_user(block: dict[str, Any]) -> None:
        # Tool results and any text after them share one user message.
        if messages and messages[-1]["role"] == "user":
            messages[-1]["content"].append(block)
        else:
            messages.append({"role": "user", "content": [block]})

    for item in items:
        role = item.get("role")
        if role == "user":
            add_user({"type": "text", "text": item["text"]})
        elif role == "tool":
            add_user(
                {
                    "type": "tool_result",
                    "tool_use_id": item["call_id"],
                    "content": item["content"],
                }
            )
        elif role == "assistant":
            content = _anthropic_assistant_content(item)
            if content:
                messages.append({"role": "assistant", "content": content})
        else:
            raise ValueError(f"Unsupported item role {role!r}")
    return messages


def _anthropic_assistant_content(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = item.get("raw")
    if (
        isinstance(raw, dict)
        and raw.get("provider") == "anthropic"
        and raw.get("content")
    ):
        return list(raw["content"])
    content: list[dict[str, Any]] = []
    if item.get("text"):
        content.append({"type": "text", "text": item["text"]})
    content.extend(
        {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]}
        for c in item.get("tool_calls") or []
    )
    return content


def _from_message(message: Any, model: str) -> tuple[AssistantTurn, LlmCallUsage]:
    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        raise ModelRefusal(message.model, getattr(details, "category", None))
    text = "".join(b.text for b in message.content if b.type == "text")
    calls = [
        ToolCall(id=b.id, name=b.name, arguments=dict(b.input))
        for b in message.content
        if b.type == "tool_use"
    ]
    stop: Stop
    if message.stop_reason == "max_tokens":
        stop = "length"
    elif message.stop_reason == "model_context_window_exceeded":
        stop = "context"
    elif message.stop_reason == "tool_use" or calls:
        stop = "tool"
    else:
        stop = "end"
    raw = {
        "provider": "anthropic",
        "content": [
            b.model_dump(mode="json", exclude_none=True) for b in message.content
        ],
    }
    u = message.usage
    read = u.cache_read_input_tokens or 0
    write = u.cache_creation_input_tokens or 0
    usage = Usage(
        input=(u.input_tokens or 0) + read + write,
        output=u.output_tokens or 0,
        cache_read=read,
        cache_write=write,
    )
    record = LlmCallUsage(
        model=_base_id(message.model or model),
        provider="anthropic",
        prompt=usage.input,
        completion=usage.output,
        reasoning=_thinking_tokens(u),
        total=usage.input + usage.output,
        cache_read=read,
        cache_write=write,
    )
    return AssistantTurn(text, calls, stop, usage, raw), record


def _openai_params(
    provider: str,
    model: str,
    effort: str | None,
    system: str,
    items: list[dict[str, Any]],
    tools: list[ToolDef],
    max_tokens: int,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "system", "content": system}, *_openai_messages(items)],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                },
            }
            for tool in tools
        ],
    }
    if provider == "openai":
        params["max_completion_tokens"] = max_tokens
        # Search runs while a person waits, so never on the flex tier.
        params["service_tier"] = "default"
        if effort is not None:
            params["reasoning_effort"] = effort
    else:
        params["max_tokens"] = max_tokens
    return params


def _openai_messages(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for item in items:
        role = item.get("role")
        if role == "user":
            messages.append({"role": "user", "content": item["text"]})
        elif role == "tool":
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": item["call_id"],
                    "content": item["content"],
                }
            )
        elif role == "assistant":
            calls = item.get("tool_calls") or []
            message: dict[str, Any] = {
                "role": "assistant",
                "content": item.get("text") or (None if calls else ""),
            }
            if calls:
                message["tool_calls"] = [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": json.dumps(c["arguments"]),
                        },
                    }
                    for c in calls
                ]
            messages.append(message)
        else:
            raise ValueError(f"Unsupported item role {role!r}")
    return messages


def _parse_arguments(text: str | None) -> dict[str, Any]:
    """The call's arguments, or ``{"_raw": text}`` when they are not a JSON object."""
    if not text or not text.strip():
        return {}
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return {"_raw": text}
    return value if isinstance(value, dict) else {"_raw": text}


def _from_completion(
    completion: Any, provider: str, model: str
) -> tuple[AssistantTurn, LlmCallUsage]:
    choice = completion.choices[0] if completion.choices else None
    message = choice.message if choice is not None else None
    text = (message.content if message is not None else None) or ""
    calls = [
        ToolCall(
            id=c.id,
            name=c.function.name,
            arguments=_parse_arguments(c.function.arguments),
        )
        for c in (message.tool_calls if message is not None else None) or []
        if getattr(c, "function", None) is not None
    ]
    stop: Stop
    if choice is not None and choice.finish_reason == "length":
        stop = "length"
    elif calls:
        stop = "tool"
    else:
        stop = "end"
    u = completion.usage
    prompt = getattr(u, "prompt_tokens", 0) or 0
    output = getattr(u, "completion_tokens", 0) or 0
    cached = getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0
    reasoning = (
        getattr(getattr(u, "completion_tokens_details", None), "reasoning_tokens", 0)
        or 0
    )
    usage = Usage(input=prompt, output=output, cache_read=cached)
    record = LlmCallUsage(
        model=model,
        provider=provider,
        prompt=prompt,
        completion=output,
        reasoning=reasoning,
        total=prompt + output,
        cache_read=cached,
    )
    return AssistantTurn(text, calls, stop, usage), record
