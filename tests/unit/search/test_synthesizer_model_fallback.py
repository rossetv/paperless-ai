"""Tests for search.synthesizer: model selection and the model fallback chain.

These build a bare Synthesizer and assign ``_create_completion`` a
``side_effect`` mock, since they script several model attempts per call.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import openai

from common.anthropic_chat import ModelRefusal
from search.models import Answered, NeedsMore, RetrievedChunk
from search.prompts import SYNTHESISER_JSON_SCHEMA
from search.synthesizer import Synthesizer
from tests.helpers.factories import make_retrieved_chunk, make_search_settings
from tests.helpers.llm import (
    answered_response_json,
    make_authentication_error,
    make_chat_completion,
    make_internal_server_error,
)
from tests.unit.search.conftest import build_synthesizer


def _chunk(document_id: int, text: str) -> RetrievedChunk:
    """Build a RetrievedChunk for *document_id* — a terse local alias."""
    return make_retrieved_chunk(
        chunk_id=document_id * 10, document_id=document_id, text=text
    )


class TestModelSelection:
    """The synthesiser uses SEARCH_ANSWER_MODEL as the primary model."""

    def test_configured_answer_model_is_requested(self) -> None:
        chunks = [_chunk(1, "Some text.")]
        settings = make_search_settings(
            SEARCH_ANSWER_MODEL="gpt-5.4", CLASSIFY_MODELS=["gpt-5.4-mini", "gpt-5.4"]
        )
        synthesiser = build_synthesizer(
            settings, answered_response_json("answer", citations=[1])
        )
        synthesiser.synthesise("query", chunks, mode="exploratory")

        call_args = synthesiser._create_completion.call_args  # type: ignore[attr-defined]
        assert call_args is not None
        assert call_args.kwargs["model"] == "gpt-5.4"

    def test_different_configured_model_is_requested(self) -> None:
        chunks = [_chunk(1, "Some text.")]
        settings = make_search_settings(
            SEARCH_ANSWER_MODEL="gemma3:27b", CLASSIFY_MODELS=["gemma3:27b"]
        )
        synthesiser = build_synthesizer(
            settings, answered_response_json("answer", citations=[1])
        )
        synthesiser.synthesise("query", chunks, mode="final")

        call_args = synthesiser._create_completion.call_args  # type: ignore[attr-defined]
        assert call_args.kwargs["model"] == "gemma3:27b"

    def test_exactly_one_llm_call_per_synthesise(self) -> None:
        chunks = [_chunk(1, "Some text.")]
        synthesiser = build_synthesizer(
            make_search_settings(), answered_response_json("answer", citations=[1])
        )
        synthesiser.synthesise("query", chunks, mode="exploratory")

        assert synthesiser._create_completion.call_count == 1  # type: ignore[attr-defined]


class TestModelFallback:
    """When the primary model raises an OpenAI error, the next in AI_MODELS is tried."""

    def test_fallback_to_second_model_on_api_error(self) -> None:
        chunks = [_chunk(1, "Boiler warranty text.")]
        settings = make_search_settings(
            SEARCH_ANSWER_MODEL="gpt-5.4", CLASSIFY_MODELS=["gpt-5.4", "gpt-5.4-mini"]
        )
        synthesiser = Synthesizer(settings)
        # First model raises a retryable error; second model succeeds.
        synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
            side_effect=[
                make_internal_server_error(),
                make_chat_completion(
                    answered_response_json("fallback answer [1].", citations=[1])
                ),
            ]
        )

        outcome = synthesiser.synthesise("query", chunks, mode="exploratory")

        assert synthesiser._create_completion.call_count == 2  # type: ignore[attr-defined]
        assert isinstance(outcome, Answered)


class TestApiErrorNeverEscapes:
    """synthesise() catches every openai.APIError subclass — retryable or not.

    An AuthenticationError, PermissionDeniedError or NotFoundError escaping
    synthesise() would turn every search into an unhandled 500; each degrades per
    mode instead.
    """

    def test_authentication_error_in_final_mode_returns_answered(self) -> None:
        """A wrong/expired key in final mode degrades to Answered, never raises."""
        chunks = [_chunk(1, "Some text.")]
        settings = make_search_settings(
            SEARCH_ANSWER_MODEL="gpt-5.4", CLASSIFY_MODELS=["gpt-5.4", "gpt-5.4-mini"]
        )
        synthesiser = Synthesizer(settings)
        synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
            side_effect=make_authentication_error()
        )

        with patch("search.synthesizer.log") as mock_log:
            outcome = synthesiser.synthesise("a query", chunks, mode="final")

        assert isinstance(outcome, Answered)
        mock_log.warning.assert_called()
        # Both configured models were attempted before degrading.
        assert synthesiser._create_completion.call_count == 2  # type: ignore[attr-defined]

    def test_every_model_failing_in_exploratory_mode_ends_the_search(self) -> None:
        """Refining cannot mend a provider that refuses: the outcome is an
        answer, so the search spends no more rounds."""
        chunks = [_chunk(1, "Some text.")]
        settings = make_search_settings(SEARCH_ANSWER_MODEL="m", CLASSIFY_MODELS=["m"])
        synthesiser = Synthesizer(settings)
        synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
            side_effect=make_authentication_error()
        )

        outcome = synthesiser.synthesise("a query", chunks, mode="exploratory")

        assert isinstance(outcome, Answered)
        assert outcome.answer_status == "not_found"

    def test_every_model_failing_says_the_ai_service_refused(self) -> None:
        chunks = [_chunk(1, "Some text.")]
        settings = make_search_settings(SEARCH_ANSWER_MODEL="m", CLASSIFY_MODELS=["m"])
        synthesiser = Synthesizer(settings)
        synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
            side_effect=make_authentication_error()
        )

        outcome = synthesiser.synthesise("a query", chunks, mode="final")

        assert isinstance(outcome, Answered)
        assert "refused" in outcome.answer
        assert "Settings" in outcome.answer
        assert "parseable" not in outcome.answer

    def test_a_rejected_request_says_the_ai_service_refused_it(self) -> None:
        response = MagicMock(status_code=400, headers={})
        outcome = _synthesise_failing(
            openai.BadRequestError(message="bad", response=response, body=None),
            "final",
        )

        assert isinstance(outcome, Answered)
        assert "refused" in outcome.answer

    def test_an_outage_says_the_ai_service_is_unavailable(self) -> None:
        outcome = _synthesise_failing(make_internal_server_error(), "final")

        assert isinstance(outcome, Answered)
        assert "unavailable" in outcome.answer
        assert "refused" not in outcome.answer

    def test_an_outage_in_exploratory_mode_ends_the_search(self) -> None:
        outcome = _synthesise_failing(make_internal_server_error(), "exploratory")

        assert isinstance(outcome, Answered)

    def test_a_reply_with_no_message_says_the_model_could_not_answer(self) -> None:
        empty = make_chat_completion("x")
        empty.choices = []

        outcome = _synthesise_failing(empty, "final")

        assert isinstance(outcome, Answered)
        assert "could not answer" in outcome.answer
        assert "refused" not in outcome.answer

    def test_authentication_then_success_falls_through(self) -> None:
        """A non-retryable error on model 1 still lets model 2 answer."""
        chunks = [_chunk(1, "Boiler warranty text.")]
        settings = make_search_settings(
            SEARCH_ANSWER_MODEL="gpt-5.4", CLASSIFY_MODELS=["gpt-5.4", "gpt-5.4-mini"]
        )
        synthesiser = Synthesizer(settings)
        synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
            side_effect=[
                make_authentication_error(),
                make_chat_completion(
                    answered_response_json("model two answered [1].", citations=[1])
                ),
            ]
        )

        outcome = synthesiser.synthesise("a query", chunks, mode="exploratory")

        assert isinstance(outcome, Answered)
        assert outcome.answer == "model two answered [1]."
        assert synthesiser._create_completion.call_count == 2  # type: ignore[attr-defined]


def _synthesise_failing(result: object, mode: str) -> object:
    """Synthesise once with a single model whose every call gives *result*."""
    settings = make_search_settings(SEARCH_ANSWER_MODEL="m", CLASSIFY_MODELS=["m"])
    synthesiser = Synthesizer(settings)
    kind = "side_effect" if isinstance(result, Exception) else "return_value"
    synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
        **{kind: result}
    )
    return synthesiser.synthesise("a query", [_chunk(1, "Some text.")], mode=mode)  # type: ignore[arg-type]


class TestSynthReasoningEffortForwarded:
    """The synthesiser forwards its configured reasoning_effort to the LLM call."""

    def test_synth_forwards_configured_reasoning_effort(self) -> None:
        # "medium" is the shipped default — proves the wiring forwards it verbatim.
        settings = make_search_settings(
            SEARCH_ANSWER_MODEL="gpt-5.4",
            CLASSIFY_MODELS=["gpt-5.4"],
            SEARCH_ANSWER_REASONING_EFFORT="medium",
        )
        synthesiser = build_synthesizer(
            settings, answered_response_json("ok [1].", citations=[1])
        )
        synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="exploratory"
        )

        call = synthesiser._create_completion.call_args  # type: ignore[attr-defined]
        assert call.kwargs["reasoning_effort"] == "medium"

    def test_synth_forwards_tuned_down_reasoning_effort(self) -> None:
        # The realistic per-env tuning: an operator lowers the synth to "low".
        settings = make_search_settings(
            SEARCH_ANSWER_MODEL="gpt-5.4",
            CLASSIFY_MODELS=["gpt-5.4"],
            SEARCH_ANSWER_REASONING_EFFORT="low",
        )
        synthesiser = build_synthesizer(
            settings, answered_response_json("ok [1].", citations=[1])
        )
        synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="exploratory"
        )

        call = synthesiser._create_completion.call_args  # type: ignore[attr-defined]
        assert call.kwargs["reasoning_effort"] == "low"


class TestSynthResponseFormatForwarded:
    """The synthesiser forwards a strict json_schema response_format on OpenAI."""

    def test_synth_forwards_response_format_for_openai(self) -> None:
        from search.prompts import SYNTHESISER_JSON_SCHEMA

        settings = make_search_settings(
            LLM_PROVIDER="openai",
            SEARCH_ANSWER_MODEL="gpt-5.4",
            CLASSIFY_MODELS=["gpt-5.4"],
        )
        synthesiser = build_synthesizer(
            settings, answered_response_json("ok [1].", citations=[1])
        )
        synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="exploratory"
        )

        call = synthesiser._create_completion.call_args  # type: ignore[attr-defined]
        assert call.kwargs["response_format"] == {
            "type": "json_schema",
            "json_schema": SYNTHESISER_JSON_SCHEMA,
        }

    def test_synth_omits_response_format_for_ollama(self) -> None:
        settings = make_search_settings(
            SEARCH_ANSWER_PROVIDER="ollama",
            SEARCH_ANSWER_MODEL="gemma3:27b",
            CLASSIFY_MODELS=["gemma3:27b"],
        )
        synthesiser = build_synthesizer(
            settings, answered_response_json("ok [1].", citations=[1])
        )
        synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="exploratory"
        )

        call = synthesiser._create_completion.call_args  # type: ignore[attr-defined]
        assert "response_format" not in call.kwargs


class TestSynthServiceTierForwarded:
    """The synthesiser pins the standard service tier on OpenAI, omits it elsewhere."""

    def test_synth_forwards_default_service_tier_for_openai(self) -> None:
        settings = make_search_settings(
            SEARCH_ANSWER_PROVIDER="openai",
            SEARCH_ANSWER_MODEL="gpt-5.4",
            CLASSIFY_MODELS=["gpt-5.4"],
        )
        synthesiser = build_synthesizer(
            settings, answered_response_json("ok [1].", citations=[1])
        )
        synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="exploratory"
        )

        call = synthesiser._create_completion.call_args  # type: ignore[attr-defined]
        assert call.kwargs["service_tier"] == "default"

    def test_synth_omits_service_tier_for_ollama(self) -> None:
        settings = make_search_settings(
            SEARCH_ANSWER_PROVIDER="ollama",
            SEARCH_ANSWER_MODEL="gemma3:27b",
            CLASSIFY_MODELS=["gemma3:27b"],
        )
        synthesiser = build_synthesizer(
            settings, answered_response_json("ok [1].", citations=[1])
        )
        synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="exploratory"
        )

        call = synthesiser._create_completion.call_args  # type: ignore[attr-defined]
        assert "service_tier" not in call.kwargs


class TestSynthesizerReadsClassifyModels:
    """Search synthesizer fallback chain must use CLASSIFY_MODELS, not AI_MODELS."""

    def test_fallback_chain_uses_classify_models(self) -> None:
        """When the primary model fails, the synthesizer falls back through CLASSIFY_MODELS."""
        from tests.helpers.factories import make_retrieved_chunk

        payload = answered_response_json(
            "answer via classify-fallback [1].", citations=[1]
        )
        settings = make_search_settings(
            SEARCH_ANSWER_MODEL="gpt-5.4",
            CLASSIFY_MODELS=["gpt-5.4", "gpt-5.4-mini"],
        )

        synthesiser = Synthesizer(settings)
        synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
            side_effect=[
                make_internal_server_error(),
                make_chat_completion(payload),
            ]
        )

        result = synthesiser.synthesise(
            "q",
            [make_retrieved_chunk(chunk_id=1, document_id=1)],
            mode="exploratory",
        )

        assert synthesiser._create_completion.call_count == 2  # type: ignore[attr-defined]
        assert isinstance(result, Answered)


def _synth_call_kwargs(provider: str, **overrides: object) -> dict[str, object]:
    settings = make_search_settings(
        SEARCH_ANSWER_PROVIDER=provider, REQUEST_TIMEOUT=300, **overrides
    )
    synthesiser = build_synthesizer(
        settings, answered_response_json("ok [1].", citations=[1])
    )
    synthesiser.synthesise(
        "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="exploratory"
    )
    return synthesiser._create_completion.call_args.kwargs  # type: ignore[attr-defined]


class TestSynthPerProvider:
    """What each provider is sent: cache key, effort, schema and timeout."""

    def test_openai_gets_a_stable_cache_key_and_the_timeout_cap(self) -> None:
        kwargs = _synth_call_kwargs("openai")
        assert kwargs["prompt_cache_key"] == "paperless-ai:search-answer"
        assert kwargs["timeout"] == 120

    def test_ollama_gets_no_cache_key_effort_schema_or_cap(self) -> None:
        kwargs = _synth_call_kwargs("ollama")
        for name in (
            "prompt_cache_key",
            "reasoning_effort",
            "response_format",
            "timeout",
        ):
            assert name not in kwargs

    def test_claude_gets_effort_schema_and_the_full_request_timeout(self) -> None:
        kwargs = _synth_call_kwargs("anthropic", SEARCH_ANSWER_REASONING_EFFORT="high")
        assert kwargs["reasoning_effort"] == "high"
        assert kwargs["response_format"] == {
            "type": "json_schema",
            "json_schema": SYNTHESISER_JSON_SCHEMA,
        }
        assert kwargs["timeout"] == 300
        assert "prompt_cache_key" not in kwargs
        assert "service_tier" not in kwargs


class TestSynthRefusal:
    """A refusal from every model degrades to a fallback that says it was declined."""

    def test_final_mode_refusal_is_not_presented_as_an_answer(self) -> None:
        settings = make_search_settings(
            SEARCH_ANSWER_PROVIDER="anthropic", CLASSIFY_PROVIDER="anthropic"
        )
        synthesiser = Synthesizer(settings)
        synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
            side_effect=ModelRefusal("claude", "cyber")
        )

        outcome = synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="final"
        )

        assert isinstance(outcome, Answered)
        assert outcome.answer.startswith("No answer could be produced")
        assert "declined" in outcome.answer
        assert "parseable" not in outcome.answer
        assert outcome.citations == ()

    def test_final_mode_unparseable_reply_says_the_model_could_not_answer(self) -> None:
        synthesiser = build_synthesizer(make_search_settings(), "not json at all")

        outcome = synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="final"
        )

        assert isinstance(outcome, Answered)
        assert "could not answer" in outcome.answer
        assert "refused" not in outcome.answer
        assert "declined" not in outcome.answer

    def test_exploratory_refusal_asks_for_more(self) -> None:
        settings = make_search_settings(SEARCH_ANSWER_PROVIDER="anthropic")
        synthesiser = Synthesizer(settings)
        synthesiser._create_completion = MagicMock(  # type: ignore[method-assign]
            side_effect=ModelRefusal("claude", None)
        )

        outcome = synthesiser.synthesise(
            "q", [make_retrieved_chunk(chunk_id=1, document_id=1)], mode="exploratory"
        )

        assert isinstance(outcome, NeedsMore)
