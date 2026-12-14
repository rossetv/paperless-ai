"""An OCR provider that is down, out of credit or rejecting the key leaves documents
queued, untouched."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import anthropic
import httpx2
import openai
import pytest
import structlog

from common.llm import OutagePause, _openai_holder
from common.model_compat import model_compat_cache
from ocr.provider import OcrProvider
from ocr.worker import OcrProcessor
from tests.helpers.factories import make_settings_obj
from tests.helpers.llm import make_authentication_error, make_internal_server_error
from tests.helpers.mocks import make_mock_paperless
from tests.unit.ocr.conftest import make_image, make_page_source


def _anthropic_error(cls, status, message, error_type="invalid_request_error"):
    response = httpx2.Response(
        status, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    return cls(message, response=response, body=body)


def _openai_quota_error() -> openai.RateLimitError:
    return openai.RateLimitError(
        message="You exceeded your current quota",
        response=MagicMock(status_code=429, headers={}),
        body={"code": "insufficient_quota"},
    )


@pytest.fixture(autouse=True)
def fresh_pause(monkeypatch):
    monkeypatch.setattr("ocr.worker._outage_pause", OutagePause())


@pytest.fixture()
def clients():
    """Fake chat clients in the registry, with no retry backoff."""
    orig = dict(_openai_holder._clients)
    fakes = {"openai": MagicMock(), "anthropic": MagicMock()}
    for provider, client in fakes.items():
        _openai_holder.init(provider, client)
    model_compat_cache.reset()
    # Capturing the logs also skips rendering each retry's traceback.
    with (
        structlog.testing.capture_logs(),
        patch("common.retry._sleep_backoff"),
        patch("common.llm.llm_limiter"),
        patch("ocr.worker.claim_processing_tag", return_value=True),
        patch("ocr.worker.release_processing_tag"),
        patch(
            "ocr.worker.open_page_source",
            side_effect=lambda *a, **k: make_page_source([make_image(), make_image()]),
        ),
    ):
        yield fakes
    model_compat_cache.reset()
    _openai_holder._clients = dict(orig)


def _api_call(clients, provider: str) -> MagicMock:
    if provider == "anthropic":
        return clients["anthropic"].messages.create
    return clients["openai"].chat.completions.create


def _processor(provider: str, doc_id: int = 1) -> OcrProcessor:
    models = ["claude-haiku-5-5"] if provider == "anthropic" else ["gpt-5.4-mini"]
    settings = make_settings_obj(OCR_PROVIDER=provider, OCR_MODELS=models)
    paperless = make_mock_paperless()
    doc = {"id": doc_id, "title": "Bill", "tags": [443]}
    paperless.get_document.return_value = doc
    paperless.download_content.return_value = (b"png", "image/png")
    return OcrProcessor(doc, paperless, OcrProvider(settings), settings)


def _assert_untouched(proc: OcrProcessor) -> None:
    proc.paperless_client.update_document.assert_not_called()
    proc.paperless_client.update_document_metadata.assert_not_called()


@pytest.mark.parametrize(
    ("provider", "error"),
    [
        (
            "anthropic",
            _anthropic_error(
                anthropic.BadRequestError,
                400,
                "Your credit balance is too low to access the Anthropic API.",
            ),
        ),
        ("openai", _openai_quota_error()),
        (
            "anthropic",
            _anthropic_error(anthropic.InternalServerError, 529, "Overloaded"),
        ),
        ("openai", make_internal_server_error()),
        (
            "openai",
            openai.APIConnectionError(message="unreachable", request=MagicMock()),
        ),
    ],
    ids=[
        "anthropic-credit",
        "openai-quota",
        "anthropic-overloaded",
        "openai-5xx",
        "openai-unreachable",
    ],
)
def test_an_unavailable_provider_leaves_the_document_queued_and_untouched(
    clients, provider, error
):
    _api_call(clients, provider).side_effect = error
    proc = _processor(provider)

    assert proc.process() is None

    _assert_untouched(proc)


@pytest.mark.parametrize(
    ("provider", "error"),
    [
        (
            "anthropic",
            _anthropic_error(anthropic.AuthenticationError, 401, "invalid x-api-key"),
        ),
        (
            "anthropic",
            _anthropic_error(
                anthropic.PermissionDeniedError, 403, "denied", "permission_error"
            ),
        ),
        ("openai", make_authentication_error()),
    ],
    ids=["anthropic-401", "anthropic-403", "openai-401"],
)
def test_a_rejected_key_leaves_the_document_queued_and_untouched(
    clients, provider, error
):
    _api_call(clients, provider).side_effect = error
    proc = _processor(provider)

    assert proc.process() is None

    _assert_untouched(proc)


def test_after_an_outage_the_queue_waits_for_the_next_poll(clients):
    api_call = _api_call(clients, "anthropic")
    api_call.side_effect = _anthropic_error(
        anthropic.BadRequestError, 400, "Your credit balance is too low."
    )
    _processor("anthropic", doc_id=1).process()
    calls_after_outage = api_call.call_count

    held_back = _processor("anthropic", doc_id=2)
    assert held_back.process() is None

    assert api_call.call_count == calls_after_outage
    held_back.paperless_client.get_document.assert_not_called()

    # POLL_INTERVAL is 15 seconds; a minute on, the next document is tried.
    later = _processor("anthropic", doc_id=3)
    a_minute_on = time.monotonic() + 60
    with patch("common.llm.time.monotonic", return_value=a_minute_on):
        later.process()
    assert api_call.call_count > calls_after_outage
