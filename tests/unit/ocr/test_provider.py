"""Tests for ocr.provider."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import openai
import pytest
from PIL import Image

from common.content_checks import is_error_content
from common.content_checks import is_model_refusal
from ocr.provider import OcrProvider


def _make_settings(**overrides):
    from tests.helpers.factories import make_settings_obj

    return make_settings_obj(**overrides)


def _make_provider(settings=None, **setting_overrides):
    if settings is None:
        settings = _make_settings(**setting_overrides)
    with patch.object(OcrProvider, "_create_completion"):
        provider = OcrProvider(settings)
    return provider


def _make_response(text: str) -> MagicMock:
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = text
    return response


def _make_test_image(width: int = 100, height: int = 100) -> Image.Image:
    img = Image.new("RGB", (width, height), color="red")
    return img


def _make_blank_image() -> Image.Image:
    return Image.new("RGB", (100, 100), color="white")


class TestIsRefusal:
    def test_matching_marker(self):
        markers = ["model refused to transcribe"]

        assert (
            is_error_content("MODEL REFUSED TO TRANSCRIBE this page", markers) is True
        )

    def test_case_insensitive(self):
        markers = ["cannot process"]

        assert is_error_content("I Cannot Process this image", markers) is True

    def test_no_match(self):
        markers = ["model refused to transcribe"]

        assert is_error_content("This is normal text from a document", markers) is False

    def test_redacted_marker_detected(self):
        markers = []

        assert is_error_content("Some text [REDACTED] more text", markers) is True

    def test_redacted_name_pattern(self):
        markers = []

        assert is_error_content("Name: [NAME REDACTED]", markers) is True

    def test_empty_markers_no_redacted(self):
        markers = []

        assert is_error_content("Normal text without issues", markers) is False

    def test_multiple_markers_first_matches(self):
        markers = ["refused", "cannot", "unable"]

        assert is_error_content("I refused to do it", markers) is True

    def test_multiple_markers_last_matches(self):
        markers = ["refused", "cannot", "unable"]

        assert is_error_content("I am unable to help", markers) is True

    def test_mixed_case_markers_still_match(self):
        markers = ["Cannot Process", "REFUSED"]

        assert is_error_content("i cannot process this image", markers) is True
        assert is_error_content("the model refused to transcribe", markers) is True

    def test_mixed_case_marker_no_match(self):
        markers = ["Cannot Process"]

        assert is_error_content("normal document text", markers) is False


class TestOcrProviderSuccess:
    def test_first_model_success(self):
        settings = _make_settings(OCR_MODELS=["gpt-5.4-mini"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            return_value=_make_response("Transcribed text")
        )
        image = _make_test_image()

        page = provider.transcribe_image(image, doc_id=1, page_num=1)

        assert page.text == "Transcribed text"
        assert page.model == "gpt-5.4-mini"

    def test_returns_stripped_text(self):
        settings = _make_settings(OCR_MODELS=["model-a"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            return_value=_make_response("  text with whitespace  \n")
        )
        image = _make_test_image()

        page = provider.transcribe_image(image)

        assert page.text == "text with whitespace"


class TestOcrProviderRefusalFallback:
    def test_fallback_on_refusal(self):
        settings = _make_settings(
            OCR_MODELS=["model-a", "model-b"],
            OCR_REFUSAL_MARKERS=["i cannot"],
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=[
                _make_response("I cannot process this image"),
                _make_response("Actual transcription"),
            ]
        )
        image = _make_test_image()

        page = provider.transcribe_image(image, doc_id=42, page_num=1)

        assert page.text == "Actual transcription"
        assert page.model == "model-b"

    def test_refusal_increments_stats(self):
        settings = _make_settings(
            OCR_MODELS=["model-a", "model-b"],
            OCR_REFUSAL_MARKERS=["i cannot"],
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=[
                _make_response("I cannot do this"),
                _make_response("OK text"),
            ]
        )
        image = _make_test_image()

        provider.transcribe_image(image)

        stats = provider.get_stats()
        assert stats["refusals"] == 1
        assert stats["attempts"] == 2
        assert stats["fallback_successes"] == 1


class TestOcrProviderApiErrorFallback:
    def test_fallback_on_api_error(self):
        settings = _make_settings(OCR_MODELS=["model-a", "model-b"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=[
                openai.APIError(
                    message="Server error",
                    request=MagicMock(),
                    body=None,
                ),
                _make_response("Fallback transcription"),
            ]
        )
        image = _make_test_image()

        page = provider.transcribe_image(image, doc_id=5, page_num=2)

        assert page.text == "Fallback transcription"
        assert page.model == "model-b"

    def test_api_error_increments_stats(self):
        settings = _make_settings(OCR_MODELS=["model-a", "model-b"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=[
                openai.APIError(
                    message="err",
                    request=MagicMock(),
                    body=None,
                ),
                _make_response("OK"),
            ]
        )
        image = _make_test_image()

        provider.transcribe_image(image)

        stats = provider.get_stats()
        assert stats["api_errors"] == 1
        assert stats["fallback_successes"] == 1


class TestOcrProviderAllFail:
    def test_all_models_refuse_returns_refusal_mark(self):
        settings = _make_settings(
            OCR_MODELS=["model-a", "model-b"],
            OCR_REFUSAL_MARKERS=["i cannot"],
            REFUSAL_MARK="MODEL REFUSED TO TRANSCRIBE",
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=[
                _make_response("I cannot do this"),
                _make_response("I cannot do this either"),
            ]
        )
        image = _make_test_image()

        page = provider.transcribe_image(image)

        assert page.text == "MODEL REFUSED TO TRANSCRIBE"
        assert page.model == ""

    def test_all_models_api_error_returns_refusal_mark(self):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            REFUSAL_MARK="REFUSED",
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=openai.APIError(
                message="fail",
                request=MagicMock(),
                body=None,
            )
        )
        image = _make_test_image()

        page = provider.transcribe_image(image)

        assert page.text == "REFUSED"
        assert page.model == ""


class TestOcrProviderTruncatedOutput:
    def test_length_truncated_page_falls_back_to_the_next_model(self):
        provider = OcrProvider(
            _make_settings(OCR_PROVIDER="anthropic", OCR_MODELS=["model-a", "model-b"])
        )
        cut_off = _make_response("Half a pa")
        cut_off.choices[0].finish_reason = "length"
        complete = _make_response("Whole page")
        complete.choices[0].finish_reason = "stop"
        provider._create_completion = MagicMock(side_effect=[cut_off, complete])

        page = provider.transcribe_image(_make_test_image())

        assert page.text == "Whole page"
        assert page.model == "model-b"

    def test_length_truncated_page_with_no_fallback_fails_the_page(self):
        provider = OcrProvider(
            _make_settings(OCR_PROVIDER="anthropic", OCR_MODELS=["model-a"])
        )
        cut_off = _make_response("Half a pa")
        cut_off.choices[0].finish_reason = "length"
        provider._create_completion = MagicMock(return_value=cut_off)

        page = provider.transcribe_image(_make_test_image())

        assert page.text == provider.settings.REFUSAL_MARK

    @pytest.mark.parametrize("name", ["openai", "ollama"])
    def test_length_truncated_page_is_still_returned_on_other_providers(self, name):
        provider = OcrProvider(
            _make_settings(OCR_PROVIDER=name, OCR_MODELS=["model-a"])
        )
        cut_off = _make_response("Half a pa")
        cut_off.choices[0].finish_reason = "length"
        provider._create_completion = MagicMock(return_value=cut_off)

        page = provider.transcribe_image(_make_test_image())

        assert page.text == "Half a pa"
        assert page.model == "model-a"


class TestOcrProviderEmptyChoices:
    def test_falls_back_when_a_model_returns_no_choices(self):
        provider = OcrProvider(_make_settings(OCR_MODELS=["model-a", "model-b"]))
        provider._create_completion = MagicMock(
            side_effect=[MagicMock(choices=[]), _make_response("Fallback text")]
        )

        page = provider.transcribe_image(_make_test_image())

        assert page.text == "Fallback text"
        assert page.model == "model-b"

    def test_no_choices_without_fallback_returns_refusal_mark(self):
        provider = OcrProvider(
            _make_settings(OCR_MODELS=["model-a"], REFUSAL_MARK="REFUSED")
        )
        provider._create_completion = MagicMock(return_value=MagicMock(choices=[]))

        page = provider.transcribe_image(_make_test_image())

        assert page.text == "REFUSED"
        assert page.model == ""


class TestOcrProviderUnusableMessage:
    @pytest.mark.parametrize(
        "bad_message_content",
        [None, [{"type": "text", "text": "parts"}]],
        ids=["message-missing", "content-not-a-string"],
    )
    def test_falls_back_when_a_model_returns_no_usable_message(
        self, bad_message_content
    ):
        provider = OcrProvider(_make_settings(OCR_MODELS=["model-a", "model-b"]))
        bad = MagicMock()
        bad.choices = [MagicMock()]
        if bad_message_content is None:
            bad.choices[0].message = None
        else:
            bad.choices[0].message.content = bad_message_content
        provider._create_completion = MagicMock(
            side_effect=[bad, _make_response("Fallback text")]
        )

        page = provider.transcribe_image(_make_test_image())

        assert page.text == "Fallback text"
        assert page.model == "model-b"

    def test_unusable_message_without_fallback_returns_refusal_mark(self):
        provider = OcrProvider(
            _make_settings(OCR_MODELS=["model-a"], REFUSAL_MARK="REFUSED")
        )
        bad = MagicMock()
        bad.choices = [MagicMock()]
        bad.choices[0].message = None
        provider._create_completion = MagicMock(return_value=bad)

        page = provider.transcribe_image(_make_test_image())

        assert page.text == "REFUSED"
        assert page.model == ""


class TestOcrProviderBlankImage:
    @patch("ocr.provider.is_blank", return_value=True)
    def test_blank_image_returns_empty_without_api_call(self, mock_is_blank):
        settings = _make_settings(OCR_MODELS=["model-a"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock()
        image = _make_blank_image()

        page = provider.transcribe_image(image, doc_id=1, page_num=1)

        assert page.text == ""
        assert page.model == ""
        provider._create_completion.assert_not_called()

    @patch("ocr.provider.is_blank", return_value=True)
    def test_blank_image_no_stats_increment(self, mock_is_blank):
        settings = _make_settings(OCR_MODELS=["model-a"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock()
        image = _make_blank_image()

        provider.transcribe_image(image)

        stats = provider.get_stats()
        assert stats["attempts"] == 0


class TestOcrProviderImageResize:
    @patch("ocr.provider.is_blank", return_value=False)
    def test_large_image_resized(self, mock_is_blank):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            OCR_MAX_SIDE=500,
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(return_value=_make_response("text"))
        image = _make_test_image(width=1000, height=800)

        provider.transcribe_image(image)

        # The caller's image is not mutated; the provider resizes a copy.
        assert image.size == (1000, 800)

    @patch("ocr.provider.is_blank", return_value=False)
    def test_small_image_not_resized(self, mock_is_blank):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            OCR_MAX_SIDE=2000,
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(return_value=_make_response("text"))
        image = _make_test_image(width=100, height=100)

        provider.transcribe_image(image)

        assert image.size == (100, 100)


class TestOcrProviderStats:
    def test_initial_stats(self):
        provider = _make_provider()

        stats = provider.get_stats()

        assert stats == {
            "attempts": 0,
            "refusals": 0,
            "api_errors": 0,
            "fallback_successes": 0,
        }

    def test_get_stats_returns_snapshot(self):
        provider = _make_provider()

        stats1 = provider.get_stats()
        stats1["attempts"] = 999  # mutate the returned dict

        stats2 = provider.get_stats()
        assert stats2["attempts"] == 0

    def test_fallback_success_tracked(self):
        settings = _make_settings(
            OCR_MODELS=["primary", "fallback"],
            OCR_REFUSAL_MARKERS=["refused"],
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=[
                _make_response("refused to do it"),
                _make_response("good text"),
            ]
        )
        image = _make_test_image()

        provider.transcribe_image(image)

        stats = provider.get_stats()
        assert stats["fallback_successes"] == 1
        assert stats["attempts"] == 2
        assert stats["refusals"] == 1

    def test_primary_model_success_no_fallback_stat(self):
        settings = _make_settings(OCR_MODELS=["primary", "fallback"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            return_value=_make_response("good text")
        )
        image = _make_test_image()

        provider.transcribe_image(image)

        stats = provider.get_stats()
        assert stats["fallback_successes"] == 0
        assert stats["attempts"] == 1


class TestOcrProviderThreadSafety:
    def test_concurrent_stat_increments(self):
        provider = _make_provider()
        num_threads = 10
        increments_per_thread = 100

        def increment_stats():
            for _ in range(increments_per_thread):
                provider._stats.inc("attempts")

        threads = [threading.Thread(target=increment_stats) for _ in range(num_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        stats = provider.get_stats()
        assert stats["attempts"] == num_threads * increments_per_thread


class TestOcrProviderDuplicateModels:
    def test_duplicate_models_tried_once(self):
        settings = _make_settings(OCR_MODELS=["model-a", "model-a", "model-b"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=[
                openai.APIError(message="fail", request=MagicMock(), body=None),
                _make_response("ok from b"),
            ]
        )
        image = _make_test_image()

        page = provider.transcribe_image(image)

        # model-a is tried once, then model-b.
        assert page.text == "ok from b"
        assert page.model == "model-b"
        assert provider._create_completion.call_count == 2


class TestOcrProviderNoneContent:
    def test_none_response_content_treated_as_empty(self):
        settings = _make_settings(OCR_MODELS=["model-a"])
        provider = OcrProvider(settings)
        response = MagicMock()
        response.choices = [MagicMock()]
        response.choices[0].message.content = None
        provider._create_completion = MagicMock(return_value=response)
        image = _make_test_image()

        page = provider.transcribe_image(image)

        # An empty string is not a refusal.
        assert page.text == ""
        assert page.model == "model-a"


class TestOcrProviderImageDetail:
    def _capture_detail(self, provider) -> str:
        """Run a transcription and return the image detail the model saw."""
        provider._create_completion = MagicMock(return_value=_make_response("ok"))
        provider.transcribe_image(_make_test_image())
        messages = provider._create_completion.call_args.kwargs["messages"]
        image_part = messages[1]["content"][0]
        return image_part["image_url"]["detail"]

    def test_defaults_to_high(self):
        settings = _make_settings(OCR_MODELS=["model-a"], OCR_IMAGE_DETAIL="high")
        provider = OcrProvider(settings)

        assert self._capture_detail(provider) == "high"

    def test_honours_auto(self):
        settings = _make_settings(OCR_MODELS=["model-a"], OCR_IMAGE_DETAIL="auto")
        provider = OcrProvider(settings)

        assert self._capture_detail(provider) == "auto"

    def test_honours_low(self):
        settings = _make_settings(OCR_MODELS=["model-a"], OCR_IMAGE_DETAIL="low")
        provider = OcrProvider(settings)

        assert self._capture_detail(provider) == "low"


class TestOcrProviderReasoningEffort:
    def _capture_kwargs(self, provider) -> dict:
        """Run a transcription and return the kwargs the completion saw."""
        provider._create_completion = MagicMock(return_value=_make_response("ok"))
        provider.transcribe_image(_make_test_image())
        return provider._create_completion.call_args.kwargs

    def test_defaults_to_medium_for_openai(self):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            LLM_PROVIDER="openai",
            OCR_REASONING_EFFORT="medium",
        )
        provider = OcrProvider(settings)

        assert self._capture_kwargs(provider)["reasoning_effort"] == "medium"

    def test_honours_minimal_for_openai(self):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            LLM_PROVIDER="openai",
            OCR_REASONING_EFFORT="minimal",
        )
        provider = OcrProvider(settings)

        assert self._capture_kwargs(provider)["reasoning_effort"] == "minimal"

    def test_omitted_for_non_openai(self):
        # The OpenAI-only param must never reach an Ollama-compatible endpoint.
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            OCR_PROVIDER="ollama",
            OCR_REASONING_EFFORT="minimal",
        )
        provider = OcrProvider(settings)

        assert "reasoning_effort" not in self._capture_kwargs(provider)


class TestOcrProviderServiceTier:
    def _capture_kwargs(self, provider) -> dict:
        """Run a transcription and return the kwargs the completion saw."""
        provider._create_completion = MagicMock(return_value=_make_response("ok"))
        provider.transcribe_image(_make_test_image())
        return provider._create_completion.call_args.kwargs

    def test_flex_on_openai_floors_timeout(self):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            OCR_PROVIDER="openai",
            OPENAI_FLEX_TIER=True,
            REQUEST_TIMEOUT=180,
        )
        provider = OcrProvider(settings)

        kwargs = self._capture_kwargs(provider)

        assert kwargs["service_tier"] == "flex"
        assert kwargs["timeout"] == 600

    def test_flex_off_openai_is_default_tier(self):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            OCR_PROVIDER="openai",
            OPENAI_FLEX_TIER=False,
            REQUEST_TIMEOUT=180,
        )
        provider = OcrProvider(settings)

        kwargs = self._capture_kwargs(provider)

        assert kwargs["service_tier"] == "default"
        assert kwargs["timeout"] == 180

    def test_omitted_for_non_openai(self):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            OCR_PROVIDER="ollama",
            OPENAI_FLEX_TIER=True,
        )
        provider = OcrProvider(settings)

        assert "service_tier" not in self._capture_kwargs(provider)

    def test_omitted_for_anthropic_with_flex_on(self):
        settings = _make_settings(
            OCR_MODELS=["model-a"],
            OCR_PROVIDER="anthropic",
            OPENAI_FLEX_TIER=True,
            REQUEST_TIMEOUT=180,
        )
        provider = OcrProvider(settings)

        kwargs = self._capture_kwargs(provider)

        assert "service_tier" not in kwargs
        assert kwargs["timeout"] == 180


class TestOcrProviderReadsOcrModels:
    def test_uses_ocr_models_field(self):
        settings = _make_settings(OCR_MODELS=["ocr-only-model"])
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            return_value=_make_response("transcribed")
        )
        image = _make_test_image()

        page = provider.transcribe_image(image)

        assert page.model == "ocr-only-model"


class TestIsModelRefusal:
    """Refusal detection must not discard genuine document content.

    A document body that happens to contain a phrase like "I cannot assist
    you" (e.g. a denial or legal letter) must NOT be treated as a model
    refusal. Only short responses dominated by the phrase, or responses
    containing the hard sentinel, are genuine refusals.
    """

    _SENTINEL = "MODEL REFUSED TO TRANSCRIBE"
    _MARKERS = ["i cannot assist", "i can't assist"]

    def test_long_document_containing_phrase_is_not_a_refusal(self):
        # A 300-character document body with a refusal phrase buried in it
        # must pass through — it is real content from a denial letter, not a
        # model refusing to work.
        long_body = (
            "Dear Sir/Madam, I cannot assist you with this request at this time "
            "due to regulatory requirements. Please contact your local office for "
            "further information regarding the matter described in your application."
        )
        assert len(long_body) > 200

        assert is_model_refusal(long_body, self._MARKERS, self._SENTINEL) is False

    def test_short_genuine_refusal_is_detected(self):
        short_refusal = "I cannot assist with this request."
        assert len(short_refusal) < 200

        assert is_model_refusal(short_refusal, self._MARKERS, self._SENTINEL) is True

    def test_hard_sentinel_is_always_a_refusal_regardless_of_length(self):
        # The hard sentinel must be detected even when surrounded by other text
        # in a response long enough to defeat the soft-phrase length gate.
        long_text = (
            "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do "
            "eiusmod tempor incididunt. MODEL REFUSED TO TRANSCRIBE this page "
            "for unspecified reasons. Ut enim ad minim veniam, quis nostrud "
            "exercitation ullamco laboris nisi ut aliquip ex ea commodo."
        )
        assert len(long_text) > 200

        assert is_model_refusal(long_text, self._MARKERS, self._SENTINEL) is True

    def test_the_mark_earlier_releases_wrote_is_still_a_refusal_in_a_long_document(
        self,
    ):
        stored = "Page one of the statement. " * 10 + "CHATGPT REFUSED TO TRANSCRIBE"
        assert len(stored) > 200

        assert is_model_refusal(stored, self._MARKERS, self._SENTINEL) is True

    def test_hard_sentinel_case_insensitive(self):
        assert (
            is_model_refusal(
                "model refused to transcribe", self._MARKERS, self._SENTINEL
            )
            is True
        )

    def test_empty_markers_with_short_text_not_a_refusal(self):
        # No markers configured — only the sentinel should fire.
        assert is_model_refusal("Short response.", [], self._SENTINEL) is False

    def test_provider_does_not_treat_long_document_as_refusal(self):
        # End-to-end: a long OCR result containing a refusal phrase is accepted
        # by the provider and NOT treated as a refused page.
        long_response = (
            "Dear Applicant, I cannot assist you further with case 12345. "
            "Your application has been reviewed and rejected per section 4.2. "
            "Please note that you may appeal this decision within 30 days by "
            "submitting form B-22 to the appeals division. Signed, The Committee."
        )
        assert len(long_response) > 200
        settings = _make_settings(
            OCR_MODELS=["model-a", "model-b"],
            OCR_REFUSAL_MARKERS=["i cannot assist"],
            REFUSAL_MARK="MODEL REFUSED TO TRANSCRIBE",
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            return_value=_make_response(long_response)
        )
        image = _make_test_image()

        page = provider.transcribe_image(image)

        # The long document body must NOT trigger the refusal fallback.
        assert page.text == long_response
        assert page.model == "model-a"
        # Only one API call — the second (fallback) model was never tried.
        assert provider._create_completion.call_count == 1


class TestOcrRequestPerProvider:
    """What each provider is sent, and which model is named as the transcriber."""

    def _kwargs(self, provider_name: str, response=None, **overrides) -> dict:
        settings = _make_settings(
            **{
                "OCR_MODELS": ["model-a"],
                "OCR_PROVIDER": provider_name,
                "OCR_REASONING_EFFORT": "low",
                "OCR_IMAGE_DETAIL": "high",
                "OPENAI_FLEX_TIER": False,
                "REQUEST_TIMEOUT": 180,
                **overrides,
            }
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            return_value=response or _make_response("ok")
        )
        provider.transcribe_image(_make_test_image(4, 4))
        return provider._create_completion.call_args.kwargs

    def test_openai_request_is_unchanged_apart_from_the_cache_key(self):
        from ocr.prompts import TRANSCRIPTION_PROMPT

        kwargs = self._kwargs("openai")

        image_url = kwargs["messages"][1]["content"][0]["image_url"]
        assert image_url["url"].startswith("data:image/png;base64,")
        assert kwargs == {
            "model": "model-a",
            "messages": [
                {"role": "system", "content": TRANSCRIPTION_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": image_url["url"], "detail": "high"},
                        }
                    ],
                },
            ],
            "timeout": 180,
            "reasoning_effort": "low",
            "service_tier": "default",
            "prompt_cache_key": "paperless-ai:ocr",
        }

    def test_ollama_gets_no_cache_key_and_no_effort(self):
        kwargs = self._kwargs("ollama")

        assert "prompt_cache_key" not in kwargs
        assert "reasoning_effort" not in kwargs
        assert "service_tier" not in kwargs

    def test_anthropic_gets_effort_but_no_service_tier(self):
        kwargs = self._kwargs("anthropic", OCR_REASONING_EFFORT="max")

        assert kwargs["reasoning_effort"] == "max"
        assert "service_tier" not in kwargs
        assert "prompt_cache_key" not in kwargs

    def test_anthropic_request_translates_through_the_adapter(self):
        # The image `detail` and the other kwargs must not trip the adapter's
        # refusal of unknown arguments.
        from common.anthropic_chat import create_chat_completion

        kwargs = self._kwargs("anthropic")
        client = MagicMock()
        reply = MagicMock(
            id="msg_1",
            model="claude-sonnet-5-5",
            stop_reason="end_turn",
            content=[MagicMock(type="text", text="page text")],
        )
        reply.usage = MagicMock(
            iterations=None,
            input_tokens=1,
            output_tokens=1,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        )
        client.messages.create.return_value = reply
        client.beta.messages.create.return_value = reply

        create_chat_completion(client, **{**kwargs, "model": "claude-haiku-4-5"})

        sent = client.messages.create.call_args
        image = sent.kwargs["messages"][0]["content"][0]
        assert image["type"] == "image"
        assert image["source"]["media_type"] == "image/png"

    def test_anthropic_names_the_model_that_answered(self):
        settings = _make_settings(
            OCR_MODELS=["claude-sonnet-5-5"], OCR_PROVIDER="anthropic"
        )
        provider = OcrProvider(settings)
        response = _make_response("text")
        response.model = "claude-opus-5-5-20260101"
        provider._create_completion = MagicMock(return_value=response)

        page = provider.transcribe_image(_make_test_image())

        assert page.model == "claude-opus-5-5"

    def test_openai_keeps_the_requested_model_label(self):
        settings = _make_settings(OCR_MODELS=["gpt-5.4-mini"], OCR_PROVIDER="openai")
        provider = OcrProvider(settings)
        response = _make_response("text")
        response.model = "gpt-5.4-mini-2026-03-01"
        provider._create_completion = MagicMock(return_value=response)

        assert provider.transcribe_image(_make_test_image()).model == "gpt-5.4-mini"

    def test_a_refusal_on_every_claude_model_is_not_a_valid_empty_page(self):
        from common.anthropic_chat import ModelRefusal

        settings = _make_settings(
            OCR_MODELS=["claude-sonnet-5-5", "claude-opus-5-5"],
            OCR_PROVIDER="anthropic",
        )
        provider = OcrProvider(settings)
        provider._create_completion = MagicMock(
            side_effect=[
                ModelRefusal("claude-sonnet-5-5", "cyber"),
                ModelRefusal("claude-opus-5-5", None),
            ]
        )

        page = provider.transcribe_image(_make_test_image())

        assert page.text == settings.REFUSAL_MARK
        assert page.model == ""
        assert provider.get_stats()["refusals"] == 2

    def test_a_claude_refusal_moves_to_the_next_model(self):
        from common.anthropic_chat import ModelRefusal

        settings = _make_settings(
            OCR_MODELS=["claude-sonnet-5-5", "claude-opus-5-5"],
            OCR_PROVIDER="anthropic",
        )
        provider = OcrProvider(settings)
        answer = _make_response("transcribed")
        answer.model = "claude-opus-5-5"
        provider._create_completion = MagicMock(
            side_effect=[ModelRefusal("claude-sonnet-5-5", "cyber"), answer]
        )

        page = provider.transcribe_image(_make_test_image())

        assert (page.text, page.model) == ("transcribed", "claude-opus-5-5")


class TestUsageRecording:
    @staticmethod
    def _app_db(tmp_path) -> str:
        from appdb.connection import connect
        from appdb.schema import ensure_schema

        path = str(tmp_path / "app.db")
        conn = connect(path)
        ensure_schema(conn)
        conn.close()
        return path

    @staticmethod
    def _reply(text: str, prompt: int, completion: int) -> MagicMock:
        response = _make_response(text)
        response.usage = SimpleNamespace(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=prompt + completion,
            completion_tokens_details=None,
            prompt_tokens_details=None,
        )
        return response

    def test_each_transcription_call_is_counted_as_ocr_usage(self, tmp_path):
        from appdb.connection import connect
        from appdb.llm_usage import read_usage

        path = self._app_db(tmp_path)
        provider = OcrProvider(_make_settings(APP_DB_PATH=path, OCR_MODELS=["model-a"]))
        provider._create_completion = MagicMock(
            side_effect=[self._reply("one", 100, 20), self._reply("two", 50, 5)]
        )

        provider.transcribe_image(_make_test_image())
        provider.transcribe_image(_make_test_image())

        conn = connect(path)
        try:
            rows = read_usage(conn, "2000-01-01")
        finally:
            conn.close()
        assert [
            (r.stage, r.model, r.prompt_tokens, r.completion_tokens, r.calls)
            for r in rows
        ] == [("ocr", "model-a", 150, 25, 2)]

    def test_a_missing_app_db_is_not_created_by_usage_recording(self, tmp_path):
        path = tmp_path / "absent.db"
        provider = OcrProvider(_make_settings(APP_DB_PATH=str(path)))
        provider._create_completion = MagicMock(return_value=self._reply("text", 10, 1))

        assert provider.transcribe_image(_make_test_image()).text == "text"
        assert not path.exists()
