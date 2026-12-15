"""Tests for the usage_sink parameter on _complete_with_model_fallback."""

from types import SimpleNamespace

import pytest
from openai.types.completion_usage import CompletionUsage, PromptTokensDetails

from common.llm import LlmCallUsage, OpenAIChatMixin


class _Stub(OpenAIChatMixin):
    _STAT_KEYS = ()

    def __init__(self, completion):
        self.settings = SimpleNamespace(MAX_RETRIES=0, MAX_RETRY_BACKOFF_SECONDS=0)
        self._init_stats()
        self._completion = completion

    def _create_with_compat(self, params, model, cache_key=None):
        return self._completion  # ignore fallback, return the scripted completion


def _completion(text, *, prompt, completion, reasoning, total):
    usage = SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=reasoning),
    )
    msg = SimpleNamespace(content=text)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)


def test_usage_sink_records_served_model_and_reasoning():
    sink: list[LlmCallUsage] = []
    stub = _Stub(_completion("ok", prompt=11, completion=22, reasoning=7, total=33))
    out = stub._complete_with_model_fallback(
        primary_model="gpt-5.4-mini",
        messages=[],
        fallback_models=[],
        log_event_prefix="judge",
        usage_sink=sink,
    )
    assert out == "ok"
    assert sink == [
        LlmCallUsage(
            model="gpt-5.4-mini",
            provider="openai",
            prompt=11,
            completion=22,
            reasoning=7,
            total=33,
        )
    ]


class _AnthropicStub(_Stub):
    _provider = "anthropic"


@pytest.mark.parametrize(
    ("stub_class", "expected"),
    [(_AnthropicStub, "claude-opus-5"), (_Stub, "claude-fable-5-2")],
)
def test_usage_is_recorded_under_the_model_that_answered_only_for_anthropic(
    stub_class, expected
):
    completion = _completion("ok", prompt=1, completion=2, reasoning=0, total=3)
    completion.model = "claude-opus-5"
    sink: list[LlmCallUsage] = []
    stub_class(completion)._complete_with_model_fallback(
        primary_model="claude-fable-5-2",
        messages=[],
        fallback_models=[],
        log_event_prefix="x",
        usage_sink=sink,
    )
    assert [u.model for u in sink] == [expected]


def test_no_sink_means_no_capture_and_unchanged_return():
    stub = _Stub(_completion("ok", prompt=1, completion=2, reasoning=0, total=3))
    out = stub._complete_with_model_fallback(
        primary_model="m",
        messages=[],
        fallback_models=[],
        log_event_prefix="x",
    )
    assert out == "ok"


def test_absent_usage_records_zeros():
    sink: list[LlmCallUsage] = []
    completion = _completion("ok", prompt=0, completion=0, reasoning=0, total=0)
    completion.usage = None
    stub = _Stub(completion)
    stub._complete_with_model_fallback(
        primary_model="m",
        messages=[],
        fallback_models=[],
        log_event_prefix="x",
        usage_sink=sink,
    )
    assert sink == [
        LlmCallUsage(
            model="m", provider="openai", prompt=0, completion=0, reasoning=0, total=0
        )
    ]


class _PerModelStub(_Stub):
    def __init__(self, by_model):
        super().__init__(None)
        self._by_model = by_model

    def _create_with_compat(self, params, model, cache_key=None):
        return self._by_model[model]


def _no_choices(total):
    usage = SimpleNamespace(
        prompt_tokens=1,
        completion_tokens=0,
        total_tokens=total,
        completion_tokens_details=None,
    )
    return SimpleNamespace(choices=[], usage=usage)


def test_reply_without_choices_falls_back_to_next_model_and_keeps_usage():
    sink: list[LlmCallUsage] = []
    stub = _PerModelStub(
        {
            "a": _no_choices(5),
            "b": _completion("from b", prompt=2, completion=3, reasoning=0, total=5),
        }
    )
    out = stub._complete_with_model_fallback(
        primary_model="a",
        messages=[],
        fallback_models=["b"],
        log_event_prefix="x",
        usage_sink=sink,
    )
    assert out == "from b"
    assert [u.model for u in sink] == ["a", "b"]


def test_reply_without_choices_and_no_fallback_ends_like_exhausted_chain():
    sink: list[LlmCallUsage] = []
    stub = _PerModelStub({"a": _no_choices(5)})
    out = stub._complete_with_model_fallback(
        primary_model="a",
        messages=[],
        fallback_models=[],
        log_event_prefix="x",
        usage_sink=sink,
    )
    assert out is None
    assert len(sink) == 1


def _unusable_message(content, *, message_missing):
    reply = _completion("", prompt=1, completion=0, reasoning=0, total=5)
    reply.choices[0].message = (
        None if message_missing else SimpleNamespace(content=content)
    )
    return reply


@pytest.mark.parametrize(
    ("content", "message_missing"),
    [(None, True), ([{"type": "text", "text": "parts"}], False)],
    ids=["message-missing", "content-not-a-string"],
)
def test_reply_without_usable_message_falls_back_to_next_model_and_keeps_usage(
    content, message_missing
):
    sink: list[LlmCallUsage] = []
    stub = _PerModelStub(
        {
            "a": _unusable_message(content, message_missing=message_missing),
            "b": _completion("from b", prompt=2, completion=3, reasoning=0, total=5),
        }
    )
    out = stub._complete_with_model_fallback(
        primary_model="a",
        messages=[],
        fallback_models=["b"],
        log_event_prefix="x",
        usage_sink=sink,
    )
    assert out == "from b"
    assert [u.model for u in sink] == ["a", "b"]


def test_reply_without_usable_message_and_no_fallback_returns_none():
    stub = _PerModelStub({"a": _unusable_message(None, message_missing=True)})
    out = stub._complete_with_model_fallback(
        primary_model="a",
        messages=[],
        fallback_models=[],
        log_event_prefix="x",
    )
    assert out is None


def test_openai_cached_tokens_are_recorded_as_a_cache_read():
    usage = CompletionUsage(
        prompt_tokens=1000,
        completion_tokens=50,
        total_tokens=1050,
        prompt_tokens_details=PromptTokensDetails(cached_tokens=768),
    )
    reply = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))], usage=usage
    )
    sink: list[LlmCallUsage] = []
    _Stub(reply)._complete_with_model_fallback(
        primary_model="gpt-5.4-mini",
        messages=[],
        fallback_models=[],
        log_event_prefix="judge",
        usage_sink=sink,
    )
    assert (sink[0].prompt, sink[0].cache_read, sink[0].cache_write) == (1000, 768, 0)


def _anthropic_completion(model, attempts, *, reasoning=4):
    completion = _completion("ok", prompt=0, completion=0, reasoning=reasoning, total=0)
    completion.model = model
    completion.usage.prompt_tokens = sum(a["prompt"] for a in attempts)
    completion.usage.completion_tokens = sum(a["completion"] for a in attempts)
    completion.usage.total_tokens = (
        completion.usage.prompt_tokens + completion.usage.completion_tokens
    )
    completion.usage.attempts = attempts
    return completion


def _run(stub_class, completion):
    sink: list[LlmCallUsage] = []
    stub_class(completion)._complete_with_model_fallback(
        primary_model="claude-fable-5-2",
        messages=[],
        fallback_models=[],
        log_event_prefix="x",
        usage_sink=sink,
    )
    return sink


def test_each_refusal_fallback_attempt_is_recorded_at_its_own_model():
    attempts = [
        {
            "model": "claude-fable-5-2",
            "prompt": 105,
            "completion": 7,
            "cache_read": 0,
            "cache_write": 5,
        },
        {
            "model": "claude-sonnet-5-5-20260101",
            "prompt": 60,
            "completion": 3,
            "cache_read": 50,
            "cache_write": 0,
        },
    ]
    sink = _run(_AnthropicStub, _anthropic_completion("claude-sonnet-5-5", attempts))
    assert sink == [
        LlmCallUsage(
            model="claude-fable-5-2",
            provider="anthropic",
            prompt=105,
            completion=7,
            reasoning=0,
            total=112,
            cache_read=0,
            cache_write=5,
        ),
        LlmCallUsage(
            model="claude-sonnet-5-5",
            provider="anthropic",
            prompt=60,
            completion=3,
            reasoning=4,
            total=63,
            cache_read=50,
            cache_write=0,
            continues_request=True,
        ),
    ]
    assert sum(u.total for u in sink) == 175


def test_single_attempt_is_recorded_once_under_the_base_id():
    attempts = [
        {
            "model": "claude-sonnet-5-5-20260101",
            "prompt": 9,
            "completion": 2,
            "cache_read": 0,
            "cache_write": 0,
        }
    ]
    sink = _run(
        _AnthropicStub, _anthropic_completion("claude-sonnet-5-5-20260101", attempts)
    )
    assert [(u.model, u.prompt, u.completion) for u in sink] == [
        ("claude-sonnet-5-5", 9, 2)
    ]


def test_attempts_are_ignored_off_anthropic():
    attempts = [
        {"model": "a", "prompt": 1, "completion": 1, "cache_read": 0, "cache_write": 0},
        {"model": "b", "prompt": 1, "completion": 1, "cache_read": 0, "cache_write": 0},
    ]
    sink = _run(_Stub, _anthropic_completion("gpt-5.4-mini-20260101", attempts))
    assert [u.model for u in sink] == ["claude-fable-5-2"]


class _RealCompat(OpenAIChatMixin):
    """Uses the real ``_create_with_compat`` with a scripted send."""

    _STAT_KEYS = ()

    def __init__(self, completion):
        self.settings = SimpleNamespace(MAX_RETRIES=0, MAX_RETRY_BACKOFF_SECONDS=0)
        self._init_stats()
        self._completion = completion

    def _send_with_compat(self, params, model, cache_key=None):
        return self._completion, "reply"


def test_usage_recorder_gets_each_successful_call():
    got: list[LlmCallUsage] = []
    stub = _RealCompat(_completion("ok", prompt=5, completion=6, reasoning=1, total=11))
    stub.usage_recorder = got.append

    stub._create_with_compat({}, "gpt-5.4-mini")

    assert [(u.model, u.prompt, u.completion, u.reasoning) for u in got] == [
        ("gpt-5.4-mini", 5, 6, 1)
    ]


def test_failing_recorder_does_not_fail_the_call():
    completion = _completion("ok", prompt=1, completion=1, reasoning=0, total=2)
    stub = _RealCompat(completion)

    def boom(_usage):
        raise RuntimeError("db locked")

    stub.usage_recorder = boom

    assert stub._create_with_compat({}, "m") is completion


def test_no_recorder_for_a_failed_call():
    got: list[LlmCallUsage] = []
    stub = _RealCompat(None)
    stub.usage_recorder = got.append

    assert stub._create_with_compat({}, "m") is None
    assert got == []
