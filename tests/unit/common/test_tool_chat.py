"""Tests for common.tool_chat, with fakes at the SDK boundary."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
import openai
import pytest
from anthropic.types import Message
from openai.types.chat import ChatCompletion

from common.concurrency import llm_limiter
from common.llm import LlmCallUsage, set_chat_client
from common.tool_chat import ToolCall, ToolDef, ToolsUnsupported, run_turn

_TOOLS = [
    ToolDef(
        name="semantic_search",
        description="Find passages.",
        input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
    )
]
_SYSTEM = "You answer questions about an archive."


class _Recorder:
    """Records each request and answers from a queue of replies."""

    def __init__(self, replies: list[Any]) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.requests.append(copy.deepcopy(kwargs))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _anthropic_client(replies: list[Any]) -> tuple[Any, _Recorder]:
    recorder = _Recorder(replies)
    return SimpleNamespace(messages=recorder), recorder


def _openai_client(replies: list[Any]) -> tuple[Any, _Recorder]:
    recorder = _Recorder(replies)
    return SimpleNamespace(chat=SimpleNamespace(completions=recorder)), recorder


def _message(content: list[dict[str, Any]], stop: str, **usage: int) -> Message:
    return Message.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-5",
            "content": content,
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5, **usage},
        }
    )


def _completion(message: dict[str, Any], finish: str) -> ChatCompletion:
    return ChatCompletion.model_validate(
        {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "gpt-test",
            "choices": [{"index": 0, "finish_reason": finish, "message": message}],
            "usage": {
                "prompt_tokens": 40,
                "completion_tokens": 7,
                "total_tokens": 47,
                "prompt_tokens_details": {"cached_tokens": 30},
            },
        }
    )


@pytest.fixture(autouse=True)
def _settings():
    llm_limiter.init(0)
    settings = SimpleNamespace(
        MAX_RETRIES=3, MAX_RETRY_BACKOFF_SECONDS=1, REQUEST_TIMEOUT=60
    )
    with patch("common.tool_chat.current_settings", return_value=settings):
        yield settings
    for provider in ("openai", "ollama", "anthropic"):
        set_chat_client(provider, None)


def _turn(provider: str, items: list[dict[str, Any]], **overrides: Any) -> Any:
    kwargs: dict[str, Any] = {
        "provider": provider,
        "model": "claude-sonnet-5-5" if provider == "anthropic" else "gpt-test",
        "effort": "medium" if provider != "ollama" else None,
        "system": _SYSTEM,
        "items": items,
        "tools": _TOOLS,
        "max_tokens": 4000,
        "step": "answer",
    }
    kwargs.update(overrides)
    return run_turn(**kwargs)


_THINKING = {"type": "thinking", "thinking": "Search first.", "signature": "sig-abc"}
_REDACTED = {"type": "redacted_thinking", "data": "opaque-bytes"}
_TOOL_USE = {
    "type": "tool_use",
    "id": "toolu_1",
    "name": "semantic_search",
    "input": {"query": "boiler service"},
}


class TestAnthropic:
    def test_request_carries_tools_system_and_one_top_level_cache_breakpoint(self):
        client, sent = _anthropic_client(
            [_message([{"type": "text", "text": "Hi"}], "end_turn")]
        )
        set_chat_client("anthropic", client)

        _turn("anthropic", [{"role": "user", "text": "When was the boiler serviced?"}])

        request = sent.requests[0]
        assert request["tools"] == [
            {
                "name": "semantic_search",
                "description": "Find passages.",
                "input_schema": _TOOLS[0].input_schema,
            }
        ]
        assert request["system"] == _SYSTEM
        assert request["cache_control"] == {"type": "ephemeral"}
        assert "tool_choice" not in request
        assert request["output_config"] == {"effort": "medium"}

    def test_a_two_turn_tool_loop_replays_thinking_unchanged(self):
        client, sent = _anthropic_client(
            [
                _message(
                    [
                        _THINKING,
                        _REDACTED,
                        {"type": "text", "text": "Looking."},
                        _TOOL_USE,
                    ],
                    "tool_use",
                ),
                _message([{"type": "text", "text": "In March."}], "end_turn"),
            ]
        )
        set_chat_client("anthropic", client)
        items: list[dict[str, Any]] = [
            {"role": "user", "text": "When was the boiler serviced?"}
        ]

        first = _turn("anthropic", items)
        assert first.stop == "tool"
        assert first.text == "Looking."
        assert first.tool_calls == [
            ToolCall(
                id="toolu_1",
                name="semantic_search",
                arguments={"query": "boiler service"},
            )
        ]
        items += [
            {
                "role": "assistant",
                "text": first.text,
                "tool_calls": [
                    {"id": c.id, "name": c.name, "arguments": c.arguments}
                    for c in first.tool_calls
                ],
                "raw": first.raw,
            },
            {
                "role": "tool",
                "call_id": "toolu_1",
                "name": "semantic_search",
                "content": '{"results": []}',
            },
            {"role": "user", "text": "Answer now."},
        ]
        second = _turn("anthropic", items)

        assert second.stop == "end"
        assert second.text == "In March."
        messages = sent.requests[1]["messages"]
        assert messages[1] == {
            "role": "assistant",
            "content": [
                _THINKING,
                _REDACTED,
                {"type": "text", "text": "Looking."},
                _TOOL_USE,
            ],
        }
        assert messages[2] == {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_1",
                    "content": '{"results": []}',
                },
                {"type": "text", "text": "Answer now."},
            ],
        }
        first_request, second_request = sent.requests
        assert first_request["tools"] == second_request["tools"]
        assert first_request["system"] == second_request["system"]

    def test_raw_from_another_provider_is_dropped(self):
        client, sent = _anthropic_client(
            [_message([{"type": "text", "text": "Done."}], "end_turn")]
        )
        set_chat_client("anthropic", client)

        _turn(
            "anthropic",
            [
                {"role": "user", "text": "Q"},
                {
                    "role": "assistant",
                    "text": "",
                    "tool_calls": [
                        {"id": "c1", "name": "list_filters", "arguments": {}}
                    ],
                    "raw": {"provider": "openai", "content": "anything"},
                },
                {
                    "role": "tool",
                    "call_id": "c1",
                    "name": "list_filters",
                    "content": "{}",
                },
            ],
        )

        assert sent.requests[0]["messages"][1] == {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "c1", "name": "list_filters", "input": {}}
            ],
        }

    def test_max_tokens_stop_reads_as_length(self):
        client, _ = _anthropic_client([_message([], "max_tokens")])
        set_chat_client("anthropic", client)

        assert _turn("anthropic", [{"role": "user", "text": "Q"}]).stop == "length"

    def test_a_full_context_window_reads_apart_from_the_output_limit(self):
        stop = "model_context_window_exceeded"
        client, _ = _anthropic_client([_message([], stop)])
        set_chat_client("anthropic", client)

        assert _turn("anthropic", [{"role": "user", "text": "Q"}]).stop == "context"

    @staticmethod
    def _rejection(message: str) -> openai.BadRequestError:
        request = httpx.Request("POST", "https://api.invalid/v1/chat/completions")
        return openai.BadRequestError(
            f"Error code: 400 - {{'error': {{'message': '{message}'}}}}",
            response=httpx.Response(400, request=request),
            body={"message": message},
        )

    def test_a_rejected_parameter_is_dropped_and_the_turn_retried(self):
        client, sent = _openai_client(
            [
                self._rejection("Unsupported parameter: 'reasoning_effort'"),
                self._rejection("Unsupported parameter: 'service_tier'"),
                _completion({"role": "assistant", "content": "Hi"}, "stop"),
            ]
        )
        set_chat_client("openai", client)

        turn = _turn("openai", [{"role": "user", "text": "Q"}])

        assert turn.text == "Hi"
        assert "reasoning_effort" in sent.requests[0]
        assert "reasoning_effort" not in sent.requests[1]
        assert "service_tier" in sent.requests[1]
        assert "service_tier" not in sent.requests[2]
        assert "max_completion_tokens" in sent.requests[2]

    def test_a_parameter_that_is_rejected_again_is_not_retried_forever(self):
        client, sent = _openai_client(
            [self._rejection("Unsupported parameter: 'reasoning_effort'")] * 3
        )
        set_chat_client("openai", client)

        with pytest.raises(openai.BadRequestError):
            _turn("openai", [{"role": "user", "text": "Q"}])

        assert len(sent.requests) == 2

    def test_a_bad_request_naming_no_parameter_still_raises(self):
        client, sent = _openai_client([self._rejection("messages: invalid role")])
        set_chat_client("openai", client)

        with pytest.raises(openai.BadRequestError):
            _turn("openai", [{"role": "user", "text": "Q"}])

        assert len(sent.requests) == 1

    def test_usage_is_returned_and_handed_to_the_sink(self):
        client, _ = _anthropic_client(
            [
                _message(
                    [{"type": "text", "text": "Hi"}],
                    "end_turn",
                    cache_read_input_tokens=300,
                    cache_creation_input_tokens=200,
                )
            ]
        )
        set_chat_client("anthropic", client)

        sink: list[LlmCallUsage] = []

        turn = _turn("anthropic", [{"role": "user", "text": "Q"}], usage_sink=sink)

        assert (turn.usage.input, turn.usage.output) == (510, 5)
        assert (turn.usage.cache_read, turn.usage.cache_write) == (300, 200)
        assert sink == [
            LlmCallUsage(
                model="claude-sonnet-5-5",
                provider="anthropic",
                prompt=510,
                completion=5,
                reasoning=0,
                total=515,
                cache_read=300,
                cache_write=200,
            )
        ]


class TestOpenAI:
    def test_tool_calls_parse_and_results_go_back_as_tool_messages(self):
        client, sent = _openai_client(
            [
                _completion(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "semantic_search",
                                    "arguments": '{"query": "boiler"}',
                                },
                            }
                        ],
                    },
                    "tool_calls",
                ),
                _completion({"role": "assistant", "content": "In March."}, "stop"),
            ]
        )
        set_chat_client("openai", client)
        items: list[dict[str, Any]] = [{"role": "user", "text": "Q"}]

        first = _turn("openai", items)
        assert first.stop == "tool"
        assert first.tool_calls == [
            ToolCall(id="call_1", name="semantic_search", arguments={"query": "boiler"})
        ]
        items += [
            {
                "role": "assistant",
                "text": first.text,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "name": "semantic_search",
                        "arguments": {"query": "boiler"},
                    }
                ],
                "raw": first.raw,
            },
            {
                "role": "tool",
                "call_id": "call_1",
                "name": "semantic_search",
                "content": "[]",
            },
        ]
        second = _turn("openai", items)

        assert (second.stop, second.text) == ("end", "In March.")
        request = sent.requests[1]
        assert request["tools"] == [
            {
                "type": "function",
                "function": {
                    "name": "semantic_search",
                    "description": "Find passages.",
                    "parameters": _TOOLS[0].input_schema,
                },
            }
        ]
        assert request["messages"][0] == {"role": "system", "content": _SYSTEM}
        assert request["messages"][2]["tool_calls"][0]["function"] == {
            "name": "semantic_search",
            "arguments": '{"query": "boiler"}',
        }
        assert request["messages"][3] == {
            "role": "tool",
            "tool_call_id": "call_1",
            "content": "[]",
        }
        assert "tool_choice" not in request

    def test_malformed_arguments_come_back_raw_instead_of_crashing(self):
        client, _ = _openai_client(
            [
                _completion(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "semantic_search",
                                    "arguments": '{"query": "boi',
                                },
                            }
                        ],
                    },
                    "tool_calls",
                )
            ]
        )
        set_chat_client("openai", client)

        turn = _turn("openai", [{"role": "user", "text": "Q"}])

        assert turn.tool_calls[0].arguments == {"_raw": '{"query": "boi'}

    def test_ollama_model_without_tools_raises_tools_unsupported(self):
        request = httpx.Request("POST", "http://ollama.invalid/v1/chat/completions")
        error = openai.BadRequestError(
            "Error code: 400 - {'error': {'message': "
            "'registry.ollama.ai/library/tiny:latest does not support tools'}}",
            response=httpx.Response(400, request=request),
            body={"message": "tiny does not support tools"},
        )
        client, sent = _openai_client([error])
        set_chat_client("ollama", client)

        with pytest.raises(ToolsUnsupported):
            _turn("ollama", [{"role": "user", "text": "Q"}], model="tiny")

        assert "tool_choice" not in sent.requests[0]

    def test_usage_is_returned_and_handed_to_the_sink(self):
        client, _ = _openai_client(
            [_completion({"role": "assistant", "content": "Hi"}, "stop")]
        )
        set_chat_client("openai", client)

        sink: list[LlmCallUsage] = []

        turn = _turn("openai", [{"role": "user", "text": "Q"}], usage_sink=sink)

        assert (turn.usage.input, turn.usage.output, turn.usage.cache_read) == (
            40,
            7,
            30,
        )
        assert [(r.provider, r.model, r.prompt, r.cache_read) for r in sink] == [
            ("openai", "gpt-test", 40, 30)
        ]


class _Clock:
    """A monotonic clock that only moves when the code sleeps or a call waits."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_retries_stop_at_the_deadline():
    clock = _Clock()
    request = httpx.Request("POST", "http://api.invalid")

    class _TimingOut(_Recorder):
        def create(self, **kwargs: Any) -> Any:
            self.requests.append(kwargs)
            clock.now += kwargs["timeout"]
            raise openai.APITimeoutError(request=request)

    sent = _TimingOut([])
    set_chat_client("openai", SimpleNamespace(chat=SimpleNamespace(completions=sent)))

    with (
        patch("common.retry.time", clock),
        patch("common.tool_chat.time", clock),
        patch("common.retry.random.uniform", return_value=1.0),
        pytest.raises(openai.APITimeoutError),
    ):
        _turn("openai", [{"role": "user", "text": "Q"}], deadline=clock.now + 15)

    assert clock.now <= 1015
    assert all(r["timeout"] <= 15 for r in sent.requests)
