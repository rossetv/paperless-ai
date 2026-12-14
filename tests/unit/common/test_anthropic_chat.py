"""Tests for the OpenAI-to-Anthropic chat request adapter."""

import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from common.anthropic_chat import (
    RETRYABLE_ANTHROPIC_EXCEPTIONS,
    ModelRefusal,
    build_anthropic_client,
    create_chat_completion,
    is_credit_exhausted,
)

_USAGE = SimpleNamespace(
    input_tokens=10,
    cache_read_input_tokens=200,
    cache_creation_input_tokens=30,
    output_tokens=40,
    output_tokens_details=SimpleNamespace(thinking_tokens=25),
    iterations=None,
)


def _response(*, content=None, stop_reason="end_turn", usage=_USAGE):
    return SimpleNamespace(
        id="msg_1",
        model="claude-sonnet-5-5",
        content=content
        if content is not None
        else [SimpleNamespace(type="text", text="hello")],
        stop_reason=stop_reason,
        stop_details=None,
        usage=usage,
    )


class _Endpoint:
    def __init__(self, response):
        self.calls = []
        self._response = response

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._response


class _FakeClient:
    """Records each Messages call; ``messages`` is plain, ``beta`` has fallbacks."""

    def __init__(self, response=None):
        response = response or _response()
        self.messages = _Endpoint(response)
        self.beta = SimpleNamespace(messages=_Endpoint(response))

    @property
    def only_call(self):
        calls = self.messages.calls + self.beta.messages.calls
        assert len(calls) == 1
        return calls[0]


def _send(model="claude-haiku-5-5", messages=None, response=None, **kwargs):
    client = _FakeClient(response)
    result = create_chat_completion(
        client,
        model=model,
        messages=messages or [{"role": "user", "content": "hi"}],
        **kwargs,
    )
    return client, result


def test_system_messages_become_blocks_with_cache_control_on_the_last_only():
    client, _ = _send(
        messages=[
            {"role": "system", "content": "rules"},
            {"role": "system", "content": "more rules"},
            {"role": "user", "content": "question"},
        ]
    )
    call = client.only_call
    assert call["system"] == [
        {"type": "text", "text": "rules"},
        {"type": "text", "text": "more rules", "cache_control": {"type": "ephemeral"}},
    ]
    assert call["messages"] == [{"role": "user", "content": "question"}]


def test_text_part_cache_control_passes_through_and_data_uri_becomes_image_block():
    client, _ = _send(
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "stable",
                        "cache_control": {"type": "ephemeral"},
                    },
                    {"type": "text", "text": "varying"},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64,iVBORw0KGgo=",
                            "detail": "high",
                        },
                    },
                ],
            }
        ]
    )
    assert client.only_call["messages"][0]["content"] == [
        {"type": "text", "text": "stable", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "varying"},
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": "iVBORw0KGgo=",
            },
        },
    ]


def test_json_schema_response_format_sends_only_the_inner_schema():
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    client, _ = _send(
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "x", "strict": True, "schema": schema},
        }
    )
    assert client.only_call["output_config"] == {
        "format": {"type": "json_schema", "schema": schema}
    }


def test_json_object_response_format_sends_no_format():
    client, _ = _send(response_format={"type": "json_object"})
    assert "output_config" not in client.only_call


def test_openai_only_params_are_dropped_and_timeout_is_kept():
    client, _ = _send(
        temperature=0.2,
        top_p=0.9,
        service_tier="flex",
        prompt_cache_key="k",
        seed=1,
        timeout=42,
    )
    call = client.only_call
    assert set(call) == {"model", "messages", "max_tokens", "timeout"}
    assert call["timeout"] == 42


@pytest.mark.parametrize(
    ("model", "thinking"),
    [
        ("claude-sonnet-5-5", {"type": "between_tools"}),
        ("claude-haiku-5-5", {"type": "disabled"}),
        ("claude-sonnet-5", {"type": "disabled"}),
        ("claude-opus-5-5", None),
        ("claude-opus-5", None),
        ("claude-fable-5-2", None),
        ("claude-unreleased-9", None),
    ],
)
def test_effort_none_is_low_effort_with_the_models_thinking_off_form(model, thinking):
    client, _ = _send(model=model, reasoning_effort="none")
    call = client.only_call
    assert call["output_config"] == {"effort": "low"}
    assert call.get("thinking") == thinking


def test_other_efforts_pass_through_without_touching_thinking():
    client, _ = _send(model="claude-sonnet-5-5", reasoning_effort="max")
    call = client.only_call
    assert call["output_config"] == {"effort": "max"}
    assert "thinking" not in call


@pytest.mark.parametrize("model", ["claude-haiku-4-5-20251001", "claude-sonnet-4-5"])
def test_models_without_effort_get_no_effort_or_thinking(model):
    client, _ = _send(model=model, reasoning_effort="none")
    call = client.only_call
    assert "output_config" not in call
    assert "thinking" not in call


def test_token_cap_is_kept_exact_when_thinking_is_off():
    client, _ = _send(model="claude-haiku-5-5", reasoning_effort="none", max_tokens=300)
    assert client.only_call["max_tokens"] == 300


def test_token_cap_gets_headroom_when_the_model_may_think():
    client, _ = _send(
        model="claude-opus-5-5", reasoning_effort="none", max_completion_tokens=300
    )
    assert client.only_call["max_tokens"] > 300


def test_a_missing_token_cap_still_sends_max_tokens():
    client, _ = _send()
    assert client.only_call["max_tokens"] > 0


@pytest.mark.parametrize(
    ("model", "effort", "fallbacks"),
    [
        ("claude-opus-5-5", "low", "default"),
        ("claude-opus-5", "high", "default"),
        ("claude-fable-5-1", "medium", "default"),
        ("claude-sonnet-5-5", "high", "default"),
        (
            "claude-sonnet-5-5",
            "none",
            [{"model": "claude-sonnet-5", "thinking": {"type": "disabled"}}],
        ),
    ],
)
def test_refusal_fallback_goes_through_the_beta_endpoint(model, effort, fallbacks):
    client, _ = _send(model=model, reasoning_effort=effort)
    assert client.messages.calls == []
    call = client.beta.messages.calls[0]
    assert call["fallbacks"] == fallbacks
    assert call["betas"] == ["server-side-fallback-2026-07-01"]


@pytest.mark.parametrize("model", ["claude-haiku-5-5", "claude-sonnet-5"])
def test_models_without_fallback_use_the_plain_endpoint(model):
    client, _ = _send(model=model, reasoning_effort="low")
    assert client.beta.messages.calls == []
    assert "fallbacks" not in client.messages.calls[0]


def test_refusal_raises_with_its_category():
    response = _response(content=[], stop_reason="refusal")
    response.stop_details = SimpleNamespace(category="cyber")
    with pytest.raises(ModelRefusal) as caught:
        _send(response=response)
    assert caught.value.category == "cyber"


def test_reply_joins_text_blocks_and_skips_thinking():
    content = [
        SimpleNamespace(type="thinking", thinking="secret"),
        SimpleNamespace(type="text", text="part one, "),
        SimpleNamespace(type="text", text="part two"),
    ]
    _, result = _send(response=_response(content=content))
    choice = result.choices[0]
    assert choice.message.content == "part one, part two"
    assert choice.finish_reason == "stop"


def test_max_tokens_stop_maps_to_length():
    _, result = _send(response=_response(stop_reason="max_tokens"))
    assert result.choices[0].finish_reason == "length"


def test_usage_counts_every_input_token_and_reports_cache_and_reasoning():
    _, result = _send()
    usage = result.usage
    assert usage.prompt_tokens == 240
    assert usage.completion_tokens == 40
    assert usage.total_tokens == 280
    assert usage.prompt_tokens_details.cached_tokens == 200
    assert usage.cache_creation_input_tokens == 30
    assert usage.completion_tokens_details.reasoning_tokens == 25


def test_usage_sums_every_iteration_when_a_fallback_ran():
    declined = SimpleNamespace(
        type="message",
        input_tokens=100,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=5,
        output_tokens=7,
    )
    served = SimpleNamespace(
        type="fallback_message",
        input_tokens=100,
        cache_read_input_tokens=50,
        cache_creation_input_tokens=0,
        output_tokens=20,
    )
    usage = SimpleNamespace(
        input_tokens=100,
        cache_read_input_tokens=50,
        cache_creation_input_tokens=0,
        output_tokens=20,
        output_tokens_details=None,
        iterations=[declined, served],
    )
    _, result = _send(response=_response(usage=usage))
    assert result.usage.prompt_tokens == 255
    assert result.usage.completion_tokens == 27
    assert result.usage.prompt_tokens_details.cached_tokens == 50
    assert result.usage.cache_creation_input_tokens == 5
    assert result.usage.completion_tokens_details.reasoning_tokens == 0


def test_usage_keeps_each_attempt_with_its_own_model():
    def attempt(model, fresh, read, write, out):
        return SimpleNamespace(
            model=model,
            input_tokens=fresh,
            cache_read_input_tokens=read,
            cache_creation_input_tokens=write,
            output_tokens=out,
        )

    usage = SimpleNamespace(
        input_tokens=10,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
        output_tokens=3,
        output_tokens_details=None,
        iterations=[
            attempt("claude-fable-5-2", 100, 0, 5, 7),
            attempt("claude-sonnet-5-5", 10, 50, 0, 3),
        ],
    )
    _, result = _send(response=_response(usage=usage))
    assert result.usage.attempts == [
        {
            "model": "claude-fable-5-2",
            "prompt": 105,
            "completion": 7,
            "cache_read": 0,
            "cache_write": 5,
        },
        {
            "model": "claude-sonnet-5-5",
            "prompt": 60,
            "completion": 3,
            "cache_read": 50,
            "cache_write": 0,
        },
    ]
    assert result.usage.prompt_tokens == 165


def _status_error(cls, status, message, error_type="invalid_request_error"):
    response = httpx2.Response(
        status, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    return cls(message, response=response, body=body)


def test_outages_are_retryable_and_bad_requests_are_not():
    outages = [
        _status_error(anthropic.RateLimitError, 429, "slow down"),
        _status_error(anthropic.OverloadedError, 529, "overloaded"),
        _status_error(anthropic.InternalServerError, 500, "boom"),
        anthropic.APITimeoutError(
            request=httpx2.Request("POST", "https://api.anthropic.com")
        ),
    ]
    for error in outages:
        assert isinstance(error, RETRYABLE_ANTHROPIC_EXCEPTIONS)
    bad = _status_error(anthropic.BadRequestError, 400, "bad")
    assert not isinstance(bad, RETRYABLE_ANTHROPIC_EXCEPTIONS)


def test_credit_exhaustion_is_recognised_and_other_errors_are_not():
    low_credit = _status_error(
        anthropic.BadRequestError,
        400,
        "Your credit balance is too low to access the Anthropic API.",
    )
    payment = _status_error(
        anthropic.PaymentRequiredError, 402, "pay up", error_type="billing_error"
    )
    other = _status_error(anthropic.BadRequestError, 400, "messages: field required")
    rate = _status_error(anthropic.RateLimitError, 429, "slow down")
    assert is_credit_exhausted(low_credit)
    assert is_credit_exhausted(payment)
    assert not is_credit_exhausted(other)
    assert not is_credit_exhausted(rate)
    assert not is_credit_exhausted(ValueError("credit balance"))


def test_built_client_does_not_retry_on_its_own():
    client = build_anthropic_client("sk-ant-test", timeout=30)
    try:
        assert client.max_retries == 0
        assert client.timeout == 30
    finally:
        client.close()


def test_real_sdk_sends_the_fallback_beta_header_and_body():
    sent = []

    def handler(request):
        sent.append(request)
        return httpx2.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 3, "output_tokens": 2},
            },
        )

    client = anthropic.Anthropic(
        api_key="sk-ant-test",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        timeout=30,
        max_retries=0,
    )
    result = create_chat_completion(
        client,
        model="claude-sonnet-5-5",
        messages=[{"role": "user", "content": "hi"}],
        reasoning_effort="none",
        max_tokens=50_000,
    )
    assert result.choices[0].message.content == "ok"
    request = sent[0]
    assert request.headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    body = json.loads(request.content)
    assert body["thinking"] == {"type": "between_tools"}
    assert body["fallbacks"][0]["model"] == "claude-sonnet-5"


@pytest.mark.parametrize("name", ["stream", "tools", "n", "stop"])
def test_arguments_that_would_change_the_result_are_refused(name):
    with pytest.raises(TypeError, match=name):
        _send(**{name: True})


def test_request_timeout_status_is_retryable():
    error = _status_error(anthropic.RequestTimeoutError, 408, "timed out")
    assert isinstance(error, RETRYABLE_ANTHROPIC_EXCEPTIONS)
