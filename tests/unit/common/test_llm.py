"""Tests for common.llm helpers and the chat-completion compat layer.

Model-fallback and retry tests are in test_llm_fallback.py.
"""

from __future__ import annotations

import itertools
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import anthropic
import httpx2
import openai
import pytest
import structlog

from common.llm import (
    CALL_SUCCEEDED,
    LlmCallUsage,
    OpenAIChatMixin,
    ProviderUnavailable,
    _STRIPPABLE_PARAMS,
    _strippable_param_for_error,
    _wait_for_flex_capacity,
    extract_json_object,
    service_tier_params,
    unique_models,
    _openai_holder,
)
from common.model_compat import model_compat_cache
from tests.helpers.llm import make_authentication_error


class TestUniqueModels:
    def test_deduplicates_preserving_order(self):
        result = unique_models(["a", "b", "a", "c", "b"])
        assert result == ["a", "b", "c"]

    def test_empty_list(self):
        assert unique_models([]) == []

    def test_all_duplicates(self):
        result = unique_models(["x", "x", "x"])
        assert result == ["x"]

    def test_no_duplicates(self):
        result = unique_models(["a", "b", "c"])
        assert result == ["a", "b", "c"]

    def test_single_element(self):
        assert unique_models(["only"]) == ["only"]

    def test_preserves_insertion_order(self):
        result = unique_models(["c", "b", "a", "c", "a"])
        assert result == ["c", "b", "a"]


class TestExtractJsonObject:
    def test_valid_json_object(self):
        assert extract_json_object('{"title": "Invoice"}') == {"title": "Invoice"}

    def test_json_in_markdown_fences(self):
        text = '```json\n{"title": "Invoice"}\n```'
        assert extract_json_object(text) == {"title": "Invoice"}

    def test_json_in_bare_fences(self):
        text = '```\n{"title": "Invoice"}\n```'
        assert extract_json_object(text) == {"title": "Invoice"}

    def test_json_with_preamble_text(self):
        text = 'Here is the classification:\n{"title": "Invoice", "tags": []}'
        assert extract_json_object(text) == {"title": "Invoice", "tags": []}

    def test_json_with_trailing_text(self):
        text = '{"title": "Test"}\nSome trailing text'
        assert extract_json_object(text) == {"title": "Test"}

    def test_nested_json(self):
        text = '{"outer": {"inner": 1}}'
        assert extract_json_object(text) == {"outer": {"inner": 1}}

    def test_strict_parse_accepts_a_bare_array(self):
        """The strict json.loads path accepts non-object JSON; callers type-check."""
        assert extract_json_object("[1, 2, 3]") == [1, 2, 3]

    def test_oversized_number_raises_json_decode_error(self):
        """A number with thousands of digits must surface as JSONDecodeError."""
        text = '{"score": ' + "9" * 5000 + "}"
        with pytest.raises(json.JSONDecodeError):
            extract_json_object(text)

    def test_deeply_nested_input_raises_json_decode_error(self):
        text = "[" * 100_000 + "]" * 100_000
        with pytest.raises(json.JSONDecodeError):
            extract_json_object(text)
        with pytest.raises(json.JSONDecodeError):
            extract_json_object('{"a": ' + text + "}")

    def test_nesting_up_to_the_cap_parses_and_beyond_it_raises(self):
        assert extract_json_object("[" * 512 + "]" * 512) is not None
        with pytest.raises(json.JSONDecodeError):
            extract_json_object("[" * 513 + "]" * 513)

    def test_invalid_json_raises(self):
        with pytest.raises(json.JSONDecodeError):
            extract_json_object("this is not json at all")

    def test_empty_string_raises(self):
        with pytest.raises(json.JSONDecodeError):
            extract_json_object("")

    def test_no_closing_brace_raises(self):
        with pytest.raises(json.JSONDecodeError):
            extract_json_object('{"title": "Test"')

    def test_only_closing_brace_raises(self):
        """A closing brace before any opening brace is not recoverable."""
        with pytest.raises(json.JSONDecodeError):
            extract_json_object("} not json {")


class _TestClient(OpenAIChatMixin):
    """Concrete class to test the mixin."""

    def __init__(self, settings):
        self.settings = settings


class _ProviderAwareClient(OpenAIChatMixin):
    """A step that routes by its settings provider, like the real step providers."""

    def __init__(self, settings):
        self.settings = settings

    @property
    def _provider(self) -> str:
        return self.settings.OCR_PROVIDER


class TestProviderRouting:
    """A step's chat call routes to its own provider's client, not a global one."""

    @pytest.fixture(autouse=True)
    def _restore_holder(self):
        orig = dict(_openai_holder._clients)
        yield
        _openai_holder._clients = dict(orig)

    @patch("common.llm.llm_limiter")
    def test_routes_to_the_steps_provider_client(self, mock_limiter):
        openai_client = MagicMock(name="openai_client")
        ollama_client = MagicMock(name="ollama_client")
        _openai_holder.init("openai", openai_client)
        _openai_holder.init("ollama", ollama_client)

        settings = MagicMock()
        settings.MAX_RETRIES = 3
        settings.MAX_RETRY_BACKOFF_SECONDS = 30
        settings.OCR_PROVIDER = "ollama"
        client = _ProviderAwareClient(settings)

        client._create_completion(model="gemma3:12b", messages=[])

        ollama_client.chat.completions.create.assert_called_once()
        openai_client.chat.completions.create.assert_not_called()

    @patch("common.llm.llm_limiter")
    def test_raises_when_the_steps_provider_client_is_absent(self, mock_limiter):
        _openai_holder.init("openai", MagicMock())
        _openai_holder.init("ollama", None)

        settings = MagicMock()
        settings.MAX_RETRIES = 3
        settings.MAX_RETRY_BACKOFF_SECONDS = 30
        settings.OCR_PROVIDER = "ollama"
        client = _ProviderAwareClient(settings)

        with pytest.raises(RuntimeError, match="ollama chat client not initialised"):
            client._create_completion(model="gemma3:12b", messages=[])


class TestCreateCompletion:
    @pytest.fixture()
    def client(self):
        settings = MagicMock()
        settings.MAX_RETRIES = 3
        settings.MAX_RETRY_BACKOFF_SECONDS = 30
        return _TestClient(settings)

    @pytest.fixture(autouse=True)
    def _restore_holder(self):
        """Save and restore the holder's client registry after each test."""
        orig = dict(_openai_holder._clients)
        yield
        _openai_holder._clients = dict(orig)

    @patch("common.llm.llm_limiter")
    def test_delegates_to_openai(self, mock_limiter, client):
        mock_openai = MagicMock()
        expected = MagicMock()
        mock_openai.chat.completions.create.return_value = expected
        _openai_holder.init("openai", mock_openai)

        result = client._create_completion(
            model="gpt-5.4-mini",
            messages=[{"role": "user", "content": "hello"}],
        )

        assert result is expected
        mock_openai.chat.completions.create.assert_called_once_with(
            model="gpt-5.4-mini",
            messages=[{"role": "user", "content": "hello"}],
        )

    @patch("common.llm.llm_limiter")
    def test_uses_llm_limiter(self, mock_limiter, client):
        mock_openai = MagicMock()
        _openai_holder.init("openai", mock_openai)
        client._create_completion(model="m")

        mock_limiter.acquire.assert_called_once()

    @patch("common.llm.llm_limiter")
    def test_extra_kwargs_forwarded(self, mock_limiter, client):
        mock_openai = MagicMock()
        _openai_holder.init("openai", mock_openai)

        client._create_completion(
            model="gpt-5.4-mini",
            messages=[],
            temperature=0.5,
            max_tokens=100,
        )

        mock_openai.chat.completions.create.assert_called_once_with(
            model="gpt-5.4-mini",
            messages=[],
            temperature=0.5,
            max_tokens=100,
        )

    @patch("common.llm.llm_limiter")
    def test_raises_when_client_not_initialized(self, mock_limiter, client):
        _openai_holder._clients["openai"] = None
        with pytest.raises(RuntimeError, match="openai chat client not initialised"):
            client._create_completion(model="m")


def _bad_request(message: str) -> openai.BadRequestError:
    """Build an openai.BadRequestError carrying *message* (no token spent)."""
    response = MagicMock()
    response.status_code = 400
    response.headers = {}
    response.json.return_value = {"error": {"message": message}}
    return openai.BadRequestError(
        message=message,
        response=response,
        body={"error": {"message": message}},
    )


class TestStrippableParamForError:
    """_strippable_param_for_error names the param a 400 says is unsupported."""

    def test_temperature_unsupported(self):
        error = _bad_request("temperature is unsupported for this model")
        assert _strippable_param_for_error(error) == "temperature"

    def test_response_format_unsupported(self):
        error = _bad_request("response_format is not supported")
        assert _strippable_param_for_error(error) == "response_format"

    def test_json_schema_wording_maps_to_response_format(self):
        error = _bad_request("json_schema is not supported by this model")
        assert _strippable_param_for_error(error) == "response_format"

    def test_max_tokens_underscore_form(self):
        error = _bad_request("max_tokens is not supported")
        assert _strippable_param_for_error(error) == "max_tokens"

    def test_max_tokens_space_form(self):
        error = _bad_request("max tokens parameter not allowed")
        assert _strippable_param_for_error(error) == "max_tokens"

    def test_max_completion_tokens(self):
        error = _bad_request("max_completion_tokens is not supported")
        assert _strippable_param_for_error(error) == "max_completion_tokens"

    def test_reasoning_effort(self):
        error = _bad_request("reasoning_effort is not supported for this model")
        assert _strippable_param_for_error(error) == "reasoning_effort"

    def test_verbosity(self):
        error = _bad_request("verbosity is not a supported parameter")
        assert _strippable_param_for_error(error) == "verbosity"

    def test_unrelated_400_returns_none(self):
        error = _bad_request("messages: array too long")
        assert _strippable_param_for_error(error) is None

    def test_registry_param_keys_are_the_eight_documented(self):
        keys = {param_key for param_key, _, _ in _STRIPPABLE_PARAMS}
        assert keys == {
            "temperature",
            "response_format",
            "max_tokens",
            "max_completion_tokens",
            "reasoning_effort",
            "verbosity",
            "service_tier",
            "prompt_cache_key",
        }


class TestServiceTierParams:
    def test_flex_enabled_floors_timeout(self):
        assert service_tier_params(flex_enabled=True, request_timeout=180) == {
            "service_tier": "flex",
            "timeout": 600,
        }

    def test_flex_enabled_keeps_larger_operator_timeout(self):
        assert service_tier_params(flex_enabled=True, request_timeout=900) == {
            "service_tier": "flex",
            "timeout": 900,
        }

    def test_flex_disabled_is_standard_tier(self):
        assert service_tier_params(flex_enabled=False, request_timeout=180) == {
            "service_tier": "default",
            "timeout": 180,
        }


class _StatsClient(OpenAIChatMixin):
    """A mixin subclass that declares a subset of strip stat keys."""

    _STAT_KEYS = ("attempts", "api_errors", "temperature_retries")

    def __init__(self):
        self.settings = MagicMock()
        self._init_stats()


class _NoStatsClient(OpenAIChatMixin):
    """A mixin subclass with no stat keys (like the planner / synthesiser)."""

    _STAT_KEYS = ()

    def __init__(self):
        self.settings = MagicMock()
        self._init_stats()


class TestGuardedStatHelpers:
    """The shared compat layer records stats only when the key is declared."""

    def test_record_attempt_increments_declared_key(self):
        client = _StatsClient()
        client._record_attempt()
        assert client.get_stats()["attempts"] == 1

    def test_record_api_error_increments_declared_key(self):
        client = _StatsClient()
        client._record_api_error()
        assert client.get_stats()["api_errors"] == 1

    def test_record_strip_increments_declared_stat_key(self):
        client = _StatsClient()
        client._record_strip("temperature")
        assert client.get_stats()["temperature_retries"] == 1

    def test_record_strip_is_a_noop_for_undeclared_stat_key(self):
        client = _StatsClient()
        # verbosity_retries is not in _STAT_KEYS -> must not raise, must not add.
        client._record_strip("verbosity")
        assert "verbosity_retries" not in client.get_stats()

    def test_helpers_are_safe_when_no_stats_declared(self):
        client = _NoStatsClient()
        client._record_attempt()
        client._record_api_error()
        client._record_strip("temperature")
        assert client.get_stats() == {}


class _CompatClient(OpenAIChatMixin):
    """A mixin subclass for exercising _create_with_compat with strip stats."""

    _STAT_KEYS = (
        "attempts",
        "api_errors",
        "temperature_retries",
        "response_format_retries",
        "max_tokens_retries",
    )

    def __init__(self):
        self.settings = MagicMock()
        self._init_stats()


def _fake_completion(content: str) -> MagicMock:
    """An OpenAI-shaped completion carrying *content* as its message text."""
    choice = MagicMock()
    choice.message.content = content
    completion = MagicMock()
    completion.choices = [choice]
    return completion


def _ok_completion() -> MagicMock:
    """A successful OpenAI-shaped completion."""
    return _fake_completion("ok")


def _rate_limit_error(message: str = "rate limit reached") -> openai.RateLimitError:
    """Build an openai.RateLimitError carrying *message* (no token spent)."""
    response = MagicMock()
    response.status_code = 429
    response.headers = {}
    response.json.return_value = {"error": {"message": message}}
    return openai.RateLimitError(
        message=message,
        response=response,
        body={"error": {"message": message}},
    )


class TestCreateWithCompat:
    """OpenAIChatMixin._create_with_compat — adaptive strip-on-400 with cache."""

    @pytest.fixture(autouse=True)
    def _reset_cache(self):
        model_compat_cache.reset()
        yield
        model_compat_cache.reset()

    def test_passes_params_through_on_success(self):
        client = _CompatClient()
        client._create_completion = MagicMock(return_value=_ok_completion())

        result = client._create_with_compat(
            {"model": "m", "messages": [], "temperature": 0.2}, "m"
        )

        assert result is not None
        client._create_completion.assert_called_once_with(
            model="m", messages=[], temperature=0.2
        )

    def test_strips_temperature_on_400_and_retries(self):
        client = _CompatClient()
        client._create_completion = MagicMock(
            side_effect=[_bad_request("temperature is unsupported"), _ok_completion()]
        )

        result = client._create_with_compat(
            {"model": "m", "messages": [], "temperature": 0.2}, "m"
        )

        assert result is not None
        assert client._create_completion.call_count == 2
        assert "temperature" not in client._create_completion.call_args.kwargs
        assert client.get_stats()["temperature_retries"] == 1

    def test_records_a_strip_in_the_cache(self):
        client = _CompatClient()
        client._create_completion = MagicMock(
            side_effect=[_bad_request("temperature is unsupported"), _ok_completion()]
        )

        client._create_with_compat(
            {"model": "m", "messages": [], "temperature": 0.2}, "m"
        )

        assert "temperature" in model_compat_cache.rejected_params_for("m")

    def test_pre_strips_a_cached_rejected_param_without_a_400(self):
        model_compat_cache.record_rejected("m", "temperature")
        client = _CompatClient()
        client._create_completion = MagicMock(return_value=_ok_completion())

        client._create_with_compat(
            {"model": "m", "messages": [], "temperature": 0.2}, "m"
        )

        # One call: no wasted 400 round-trip.
        assert client._create_completion.call_count == 1
        assert "temperature" not in client._create_completion.call_args.kwargs

    def test_non_strippable_400_returns_none(self):
        client = _CompatClient()
        client._create_completion = MagicMock(
            side_effect=_bad_request("messages: array too long")
        )

        result = client._create_with_compat({"model": "m", "messages": []}, "m")

        assert result is None
        assert client.get_stats()["api_errors"] == 1

    def test_other_api_error_returns_none(self):
        client = _CompatClient()
        client._create_completion = MagicMock(
            side_effect=openai.APIError(message="boom", request=MagicMock(), body=None)
        )

        result = client._create_with_compat({"model": "m", "messages": []}, "m")

        assert result is None
        assert client.get_stats()["api_errors"] == 1

    def test_strip_loop_is_bounded_and_gives_up(self):
        """A 400 that always names a present param but never succeeds still ends."""
        client = _CompatClient()
        # Always rejects temperature; after stripping it, the SAME message no
        # longer matches a present param -> give up as api_error.
        client._create_completion = MagicMock(
            side_effect=_bad_request("temperature is unsupported")
        )

        result = client._create_with_compat(
            {"model": "m", "messages": [], "temperature": 0.2}, "m"
        )

        assert result is None
        assert client.get_stats()["temperature_retries"] == 1
        assert client.get_stats()["api_errors"] == 1
        # bounded: at most len(params)+1 attempts, never infinite.
        assert client._create_completion.call_count <= len(_STRIPPABLE_PARAMS) + 1

    def test_strips_three_distinct_params_across_three_400s(self):
        client = _CompatClient()
        client._create_completion = MagicMock(
            side_effect=[
                _bad_request("temperature is unsupported"),
                _bad_request("response_format not supported"),
                _bad_request("max_tokens not supported"),
                _ok_completion(),
            ]
        )

        result = client._create_with_compat(
            {
                "model": "m",
                "messages": [],
                "temperature": 0.2,
                "response_format": {"type": "json_schema"},
                "max_tokens": 500,
            },
            "m",
        )

        assert result is not None
        stats = client.get_stats()
        assert stats["temperature_retries"] == 1
        assert stats["response_format_retries"] == 1
        assert stats["max_tokens_retries"] == 1
        assert stats["attempts"] == 4


class TestFlexCapacityPatience:
    """_create_with_compat waits out RateLimitError on flex calls."""

    @pytest.fixture()
    def provider(self):
        model_compat_cache.reset()
        yield _CompatClient()
        model_compat_cache.reset()

    def test_flex_429_retries_until_success(self, provider, mocker):
        mocker.patch("common.llm._wait_for_flex_capacity", return_value=True)
        completion = _fake_completion("ok")
        provider._create_completion = mocker.Mock(
            side_effect=[_rate_limit_error(), _rate_limit_error(), completion]
        )
        result = provider._create_with_compat(
            {"model": "m", "messages": [], "service_tier": "flex"}, "m"
        )
        assert result is completion
        assert provider._create_completion.call_count == 3

    def test_flex_429_backoff_doubles_and_caps(self, provider, mocker):
        waits = mocker.patch("common.llm._wait_for_flex_capacity", return_value=True)
        provider._create_completion = mocker.Mock(
            side_effect=[_rate_limit_error()] * 8 + [_fake_completion("ok")]
        )
        provider._create_with_compat(
            {"model": "m", "messages": [], "service_tier": "flex"}, "m"
        )
        waited = [call.args[0] for call in waits.call_args_list]
        assert waited == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]

    def test_flex_429_aborts_on_shutdown(self, provider, mocker):
        mocker.patch("common.llm._wait_for_flex_capacity", return_value=False)
        provider._create_completion = mocker.Mock(side_effect=_rate_limit_error())
        result = provider._create_with_compat(
            {"model": "m", "messages": [], "service_tier": "flex"}, "m"
        )
        assert result is None

    def test_non_flex_429_stays_terminal(self, provider, mocker):
        wait = mocker.patch("common.llm._wait_for_flex_capacity")
        provider._create_completion = mocker.Mock(side_effect=_rate_limit_error())
        result = provider._create_with_compat({"model": "m", "messages": []}, "m")
        assert result is None
        wait.assert_not_called()

    def test_flex_quota_exhaustion_is_terminal_not_patient(self, provider, mocker):
        # insufficient_quota is also a 429, but no amount of waiting fixes an
        # empty account — the patient loop must not freeze the worker on it.
        wait = mocker.patch("common.llm._wait_for_flex_capacity")
        quota_error = openai.RateLimitError(
            message="You exceeded your current quota",
            response=MagicMock(status_code=429, headers={}),
            body={"code": "insufficient_quota"},
        )
        provider._create_completion = mocker.Mock(side_effect=quota_error)
        result = provider._create_with_compat(
            {"model": "m", "messages": [], "service_tier": "flex"}, "m"
        )
        assert result is None
        wait.assert_not_called()


class TestWaitForFlexCapacity:
    """_wait_for_flex_capacity — chunked sleep, shutdown-interruptible."""

    def test_returns_true_when_no_shutdown(self, mocker):
        mocker.patch("common.llm.is_shutdown_requested", return_value=False)
        sleep = mocker.patch("common.llm.time.sleep")
        counter = itertools.count()
        mocker.patch("common.llm.time.monotonic", side_effect=lambda: next(counter))
        assert _wait_for_flex_capacity(3.0) is True
        assert sleep.called

    def test_returns_false_immediately_on_shutdown(self, mocker):
        mocker.patch("common.llm.is_shutdown_requested", return_value=True)
        sleep = mocker.patch("common.llm.time.sleep")
        assert _wait_for_flex_capacity(3.0) is False
        sleep.assert_not_called()


class TestProviderErrorLogging:
    """Provider error messages can quote the prompt, so logs carry their kind;
    a refused (4xx) request adds the API's own message."""

    @pytest.fixture(autouse=True)
    def _reset_cache(self):
        model_compat_cache.reset()
        yield
        model_compat_cache.reset()

    @pytest.mark.parametrize(
        ("error", "service_tier", "event"),
        [
            (_bad_request("SENTINEL"), "default", "llm.request_rejected"),
            (_rate_limit_error("SENTINEL"), "default", "llm.model_failed"),
            (_rate_limit_error("SENTINEL"), "flex", "llm.flex_capacity_wait"),
            (
                openai.RateLimitError(
                    message="SENTINEL",
                    response=MagicMock(status_code=429, headers={}),
                    body={"code": "insufficient_quota"},
                ),
                "flex",
                "llm.quota_exhausted",
            ),
            (
                openai.APIConnectionError(message="SENTINEL", request=MagicMock()),
                "default",
                "llm.model_failed",
            ),
        ],
    )
    def test_failure_log_names_the_error_without_its_message(
        self, error, service_tier, event, mocker
    ):
        mocker.patch("common.llm._wait_for_flex_capacity", return_value=False)
        client = _CompatClient()
        client._create_completion = MagicMock(side_effect=error)

        with structlog.testing.capture_logs() as captured:
            client._create_with_compat(
                {"model": "m", "messages": [], "service_tier": service_tier}, "m"
            )

        logged = [e for e in captured if e["event"] == event]
        assert logged
        _assert_logs_only_what_the_api_said(error, logged[0], captured)


def _assert_logs_only_what_the_api_said(error, logged, captured):
    """The log names the error; only a 4xx other than 401 and 403 adds the
    message its API body holds."""
    assert type(error).__name__ in logged["error"]
    status = getattr(error, "status_code", None)
    api_said = "SENTINEL" in repr(getattr(error, "body", None))
    shows_message = isinstance(status, int) and 400 <= status < 500
    if shows_message and status not in (401, 403) and api_said:
        assert "SENTINEL" in logged["error"]
    else:
        assert "SENTINEL" not in repr(captured)


def _anthropic_error(cls, status, message, error_type="invalid_request_error"):
    response = httpx2.Response(
        status, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    return cls(message, response=response, body=body)


def _claude_message(text="from claude", *, stop_reason="end_turn", category=None):
    return SimpleNamespace(
        id="msg_1",
        model="claude-haiku-5-5",
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category=category),
        usage=SimpleNamespace(
            input_tokens=10,
            cache_read_input_tokens=200,
            cache_creation_input_tokens=30,
            output_tokens=40,
            output_tokens_details=None,
            iterations=None,
        ),
    )


class _StepClient(OpenAIChatMixin):
    """A step whose provider and stats are set per test."""

    _STAT_KEYS = ("attempts", "refusals", "api_errors", "prompt_cache_key_retries")

    def __init__(self, provider: str):
        self.settings = MagicMock()
        self.settings.MAX_RETRIES = 2
        self.settings.MAX_RETRY_BACKOFF_SECONDS = 0
        self._step_provider = provider
        self._init_stats()

    @property
    def _provider(self) -> str:
        return self._step_provider


@pytest.fixture()
def registry():
    """Install fake clients for every provider; restore the registry afterwards."""
    orig = dict(_openai_holder._clients)
    clients = {
        "openai": MagicMock(name="openai_client"),
        "ollama": MagicMock(name="ollama_client"),
        "anthropic": MagicMock(name="anthropic_client"),
    }
    for provider, client in clients.items():
        _openai_holder.init(provider, client)
    clients["openai"].chat.completions.create.return_value = _ok_completion()
    clients["ollama"].chat.completions.create.return_value = _ok_completion()
    clients["anthropic"].messages.create.return_value = _claude_message()
    model_compat_cache.reset()
    with patch("common.retry._sleep_backoff"), patch("common.llm.llm_limiter"):
        yield clients
    model_compat_cache.reset()
    _openai_holder._clients = dict(orig)


class TestAnthropicSteps:
    """A step on anthropic goes to the Claude client and never to another provider."""

    def test_an_anthropic_step_is_answered_by_claude_with_cache_usage(self, registry):
        sink: list[LlmCallUsage] = []
        out = _StepClient("anthropic")._complete_with_model_fallback(
            primary_model="claude-haiku-5-5",
            messages=[{"role": "user", "content": "hi"}],
            fallback_models=[],
            log_event_prefix="judge",
            usage_sink=sink,
        )

        assert out == "from claude"
        registry["openai"].chat.completions.create.assert_not_called()
        registry["ollama"].chat.completions.create.assert_not_called()
        assert sink == [
            LlmCallUsage(
                model="claude-haiku-5-5",
                provider="anthropic",
                prompt=240,
                completion=40,
                reasoning=0,
                total=280,
                cache_read=200,
                cache_write=30,
            )
        ]

    def test_an_outage_is_retried_on_claude_and_never_sent_elsewhere(self, registry):
        registry["anthropic"].messages.create.side_effect = [
            _anthropic_error(anthropic.OverloadedError, 529, "overloaded"),
            _claude_message("after the outage"),
        ]

        response = _StepClient("anthropic")._create_with_compat(
            {"model": "claude-haiku-5-5", "messages": []}, "claude-haiku-5-5"
        )

        assert response.choices[0].message.content == "after the outage"
        assert registry["anthropic"].messages.create.call_count == 2
        registry["openai"].chat.completions.create.assert_not_called()

    def test_an_outage_that_outlasts_the_retries_fails_the_model(self, registry):
        registry["anthropic"].messages.create.side_effect = _anthropic_error(
            anthropic.InternalServerError, 500, "SENTINEL"
        )
        step = _StepClient("anthropic")

        with structlog.testing.capture_logs() as captured:
            response = step._create_with_compat(
                {"model": "claude-haiku-5-5", "messages": []}, "claude-haiku-5-5"
            )

        assert response is None
        assert registry["anthropic"].messages.create.call_count == 2
        assert any(e["event"] == "llm.model_failed" for e in captured)
        assert step.get_stats()["api_errors"] == 1

    @pytest.mark.parametrize(
        ("error", "event"),
        [
            (
                _anthropic_error(
                    anthropic.BadRequestError,
                    400,
                    "SENTINEL: your credit balance is too low",
                ),
                "llm.quota_exhausted",
            ),
            (
                _anthropic_error(
                    anthropic.PaymentRequiredError, 402, "SENTINEL", "billing_error"
                ),
                "llm.quota_exhausted",
            ),
            (
                _anthropic_error(anthropic.BadRequestError, 400, "SENTINEL"),
                "llm.request_rejected",
            ),
            (
                _anthropic_error(
                    anthropic.AuthenticationError,
                    401,
                    "SENTINEL",
                    "authentication_error",
                ),
                "llm.model_failed",
            ),
        ],
    )
    def test_a_terminal_error_fails_the_model_once_and_logs_only_its_kind(
        self, registry, error, event
    ):
        registry["anthropic"].messages.create.side_effect = error
        step = _StepClient("anthropic")

        with structlog.testing.capture_logs() as captured:
            response = step._create_with_compat(
                {"model": "claude-haiku-5-5", "messages": []}, "claude-haiku-5-5"
            )

        assert response is None
        assert registry["anthropic"].messages.create.call_count == 1
        logged = [e for e in captured if e["event"] == event]
        assert logged
        _assert_logs_only_what_the_api_said(error, logged[0], captured)
        assert step.get_stats()["api_errors"] == 1

    def test_a_rejected_schema_is_retried_once_without_it(self, registry):
        registry["anthropic"].messages.create.side_effect = [
            _anthropic_error(
                anthropic.BadRequestError, 400, "The compiled grammar is too large"
            ),
            _claude_message("without the schema"),
        ]
        schema = {"type": "object", "properties": {}, "additionalProperties": False}

        response = _StepClient("anthropic")._create_with_compat(
            {
                "model": "claude-haiku-5-5",
                "messages": [{"role": "user", "content": "hi"}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "s", "schema": schema},
                },
            },
            "claude-haiku-5-5",
        )

        assert response.choices[0].message.content == "without the schema"
        calls = registry["anthropic"].messages.create.call_args_list
        assert "output_config" in calls[0].kwargs
        assert "output_config" not in calls[1].kwargs

    def test_a_schema_rejected_again_without_it_fails_the_model(self, registry):
        registry["anthropic"].messages.create.side_effect = _anthropic_error(
            anthropic.BadRequestError, 400, "Schema is too complex for compilation."
        )

        response = _StepClient("anthropic")._create_with_compat(
            {
                "model": "claude-haiku-5-5",
                "messages": [],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "s", "schema": {"type": "object"}},
                },
            },
            "claude-haiku-5-5",
        )

        assert response is None
        assert registry["anthropic"].messages.create.call_count == 2

    def test_a_400_that_is_not_about_the_schema_is_not_retried(self, registry):
        registry["anthropic"].messages.create.side_effect = _anthropic_error(
            anthropic.BadRequestError, 400, "prompt is too long: 250000 tokens"
        )

        with structlog.testing.capture_logs() as captured:
            response = _StepClient("anthropic")._create_with_compat(
                {
                    "model": "claude-haiku-5-5",
                    "messages": [],
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {"name": "s", "schema": {"type": "object"}},
                    },
                },
                "claude-haiku-5-5",
            )

        assert response is None
        assert registry["anthropic"].messages.create.call_count == 1
        assert [e["event"] for e in captured] == ["llm.request_rejected"]

    def test_a_refusal_moves_to_the_next_model_in_the_list(self, registry):
        registry["anthropic"].messages.create.side_effect = [
            _claude_message("", stop_reason="refusal", category="cyber"),
            _claude_message("from the second model"),
        ]
        step = _StepClient("anthropic")

        with structlog.testing.capture_logs() as captured:
            out = step._complete_with_model_fallback(
                primary_model="claude-haiku-5-5",
                messages=[],
                fallback_models=["claude-haiku-4-5"],
                log_event_prefix="answer",
            )

        assert out == "from the second model"
        refused = [e for e in captured if e["event"] == "llm.model_refused"]
        assert refused[0]["model"] == "claude-haiku-5-5"
        assert refused[0]["category"] == "cyber"
        assert step.get_stats()["refusals"] == 1

    def test_a_refusal_by_every_model_fails_the_call_instead_of_answering_empty(
        self, registry
    ):
        registry["anthropic"].messages.create.return_value = _claude_message(
            "", stop_reason="refusal"
        )

        out = _StepClient("anthropic")._complete_with_model_fallback(
            primary_model="claude-haiku-5-5",
            messages=[],
            fallback_models=["claude-haiku-4-5"],
            log_event_prefix="answer",
        )

        assert out is None


class TestPromptCacheKey:
    """Only OpenAI steps send the cache key; every other byte stays as it was."""

    _PARAMS = {"model": "m", "messages": [], "service_tier": "default"}

    def test_an_openai_step_adds_only_the_cache_key(self, registry):
        _StepClient("openai")._create_with_compat(
            dict(self._PARAMS), "m", cache_key="ocr"
        )

        registry["openai"].chat.completions.create.assert_called_once_with(
            **self._PARAMS, prompt_cache_key="paperless-ai:ocr"
        )

    def test_an_ollama_step_never_sends_the_cache_key(self, registry):
        _StepClient("ollama")._create_with_compat(
            dict(self._PARAMS), "m", cache_key="ocr"
        )

        registry["ollama"].chat.completions.create.assert_called_once_with(
            **self._PARAMS
        )

    def test_an_anthropic_step_never_passes_the_cache_key_on(self, registry):
        with patch(
            "common.llm.create_chat_completion", return_value=_ok_completion()
        ) as create:
            _StepClient("anthropic")._create_with_compat(
                dict(self._PARAMS), "m", cache_key="ocr"
            )

        assert create.call_args.kwargs == self._PARAMS

    def test_a_400_naming_the_cache_key_drops_it_and_retries(self, registry):
        create = registry["openai"].chat.completions.create
        create.side_effect = [
            _bad_request("Unrecognized request argument: prompt_cache_key"),
            _ok_completion(),
        ]
        step = _StepClient("openai")

        response = step._create_with_compat(dict(self._PARAMS), "m", cache_key="ocr")

        assert response is not None
        assert create.call_args.kwargs == self._PARAMS
        assert step.get_stats()["prompt_cache_key_retries"] == 1

    def test_the_model_fallback_chain_sends_the_steps_cache_key(self, registry):
        _StepClient("openai")._complete_with_model_fallback(
            primary_model="m",
            messages=[],
            fallback_models=[],
            log_event_prefix="judge",
            cache_key="search-judge",
        )

        kwargs = registry["openai"].chat.completions.create.call_args.kwargs
        assert kwargs["prompt_cache_key"] == "paperless-ai:search-judge"


class TestRaiseIfProviderUnavailable:
    """Only a step whose every call found the provider down or broke raises."""

    def _run_chain(self, step: _StepClient, models: list[str]) -> None:
        with step.raise_if_provider_unavailable():
            for model in models:
                if step._create_with_compat({"model": model, "messages": []}, model):
                    return

    def test_an_empty_account_on_every_model_raises(self, registry):
        no_credit = _anthropic_error(
            anthropic.BadRequestError, 400, "Your credit balance is too low."
        )
        registry["anthropic"].messages.create.side_effect = no_credit
        registry["anthropic"].beta.messages.create.side_effect = no_credit
        step = _StepClient("anthropic")

        with pytest.raises(ProviderUnavailable) as raised:
            self._run_chain(step, ["claude-opus-5-5", "claude-haiku-5-5"])

        assert raised.value.provider == "anthropic"
        assert "credit" in raised.value.reason

    def test_a_fallback_model_that_answers_after_an_outage_does_not_raise(
        self, registry
    ):
        registry["openai"].chat.completions.create.side_effect = [
            openai.APIConnectionError(message="down", request=MagicMock()),
            openai.APIConnectionError(message="down", request=MagicMock()),
            _ok_completion(),
        ]
        step = _StepClient("openai")

        self._run_chain(step, ["gpt-5.4", "gpt-5.4-mini"])

    def test_a_rejected_request_does_not_raise(self, registry):
        registry["anthropic"].messages.create.side_effect = _anthropic_error(
            anthropic.BadRequestError, 400, "messages: required"
        )

        self._run_chain(_StepClient("anthropic"), ["claude-haiku-5-5"])

    @pytest.mark.parametrize(
        ("provider", "error"),
        [
            ("openai", make_authentication_error()),
            (
                "anthropic",
                _anthropic_error(
                    anthropic.PermissionDeniedError,
                    403,
                    "SENTINEL",
                    "permission_error",
                ),
            ),
        ],
        ids=["openai-401", "anthropic-403"],
    )
    def test_a_rejected_key_on_every_model_raises_with_a_fixed_reason(
        self, registry, provider, error
    ):
        registry["openai"].chat.completions.create.side_effect = error
        registry["anthropic"].messages.create.side_effect = error
        registry["anthropic"].beta.messages.create.side_effect = error
        step = _StepClient(provider)

        with pytest.raises(ProviderUnavailable) as raised:
            self._run_chain(step, ["claude-opus-5-5", "claude-haiku-5-5"])

        assert raised.value.reason == "API key rejected"
        assert "SENTINEL" not in str(raised.value)

    def test_a_rejected_key_beside_an_outage_raises(self, registry):
        down = openai.APIConnectionError(message="down", request=MagicMock())
        registry["openai"].chat.completions.create.side_effect = [
            make_authentication_error(),
            *[down] * 3,
        ]

        with pytest.raises(ProviderUnavailable):
            self._run_chain(_StepClient("openai"), ["gpt-5.4", "gpt-5.4-mini"])

    def test_a_rejected_key_beside_a_rejected_request_does_not_raise(self, registry):
        registry["anthropic"].messages.create.side_effect = [
            _anthropic_error(anthropic.AuthenticationError, 401, "invalid key"),
            _anthropic_error(anthropic.BadRequestError, 400, "messages: required"),
        ]

        self._run_chain(_StepClient("anthropic"), ["claude-haiku-5-5"] * 2)

    def test_a_refusal_does_not_raise(self, registry):
        registry["anthropic"].messages.create.return_value = _claude_message(
            "", stop_reason="refusal", category="cyber"
        )

        self._run_chain(_StepClient("anthropic"), ["claude-haiku-5-5"])


def test_a_nested_outcome_record_leaves_the_outer_one_recording(registry):
    registry["openai"].chat.completions.create.return_value = _ok_completion()
    step = _StepClient("openai")

    with step.recorded_call_outcomes() as outer:
        with step.recorded_call_outcomes() as inner:
            step._create_with_compat({"model": "m", "messages": []}, "m")
        step._create_with_compat({"model": "m", "messages": []}, "m")

    assert inner == [CALL_SUCCEEDED]
    assert outer == [CALL_SUCCEEDED]
