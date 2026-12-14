"""A classification provider that is down, out of credit or rejecting the key leaves
documents queued."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import anthropic
import httpx2
import openai
import pytest
import structlog

from classifier.provider import ClassificationProvider
from classifier.taxonomy import TaxonomyContext
from classifier.worker import ClassificationProcessor
from common.llm import OutagePause, _openai_holder
from common.model_compat import model_compat_cache
from tests.helpers.llm import make_authentication_error
from tests.unit.classifier.conftest import make_doc_with_content, make_processor


def _anthropic_error(cls, status, message, error_type="invalid_request_error"):
    response = httpx2.Response(
        status, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    return cls(message, response=response, body=body)


_ANTHROPIC_NO_CREDIT = _anthropic_error(
    anthropic.BadRequestError,
    400,
    "Your credit balance is too low to access the Anthropic API.",
)
_OPENAI_NO_QUOTA = openai.RateLimitError(
    message="You exceeded your current quota",
    response=MagicMock(status_code=429, headers={}),
    body={"code": "insufficient_quota"},
)


@pytest.fixture(autouse=True)
def fresh_pause(monkeypatch):
    monkeypatch.setattr("classifier.worker._outage_pause", OutagePause())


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
        patch("classifier.worker.claim_processing_tag", return_value=True),
        patch("classifier.worker.release_processing_tag"),
    ):
        yield fakes
    model_compat_cache.reset()
    _openai_holder._clients = dict(orig)


def _api_call(clients, provider: str) -> MagicMock:
    if provider == "anthropic":
        return clients["anthropic"].messages.create
    return clients["openai"].chat.completions.create


def _processor(provider: str, doc_id: int = 1) -> ClassificationProcessor:
    models = ["claude-haiku-5-5"] if provider == "anthropic" else ["gpt-5.4-mini"]
    doc = make_doc_with_content("Invoice 42 from Acme, total 10 EUR.")
    doc["id"] = doc_id
    proc = make_processor(
        doc=doc,
        settings_overrides={"CLASSIFY_PROVIDER": provider, "CLASSIFY_MODELS": models},
    )
    proc.paperless_client.get_document.return_value = doc
    proc.classifier = ClassificationProvider(proc.settings)
    proc.taxonomy_cache.taxonomy_context.return_value = TaxonomyContext(
        correspondents=[], document_types=[], tags=[]
    )
    return proc


@pytest.mark.parametrize(
    ("provider", "error"),
    [("anthropic", _ANTHROPIC_NO_CREDIT), ("openai", _OPENAI_NO_QUOTA)],
    ids=["anthropic-credit", "openai-quota"],
)
def test_an_empty_account_leaves_the_document_queued_and_untouched(
    clients, provider, error
):
    _api_call(clients, provider).side_effect = error
    proc = _processor(provider)

    assert proc.process() is None

    proc.paperless_client.update_document_metadata.assert_not_called()
    proc.paperless_client.update_document.assert_not_called()


@pytest.mark.parametrize(
    ("provider", "error"),
    [
        ("openai", make_authentication_error()),
        (
            "anthropic",
            _anthropic_error(
                anthropic.PermissionDeniedError, 403, "denied", "permission_error"
            ),
        ),
    ],
    ids=["openai-401", "anthropic-403"],
)
def test_a_rejected_key_leaves_the_document_queued_and_untouched(
    clients, provider, error
):
    _api_call(clients, provider).side_effect = error
    proc = _processor(provider)

    assert proc.process() is None

    proc.paperless_client.update_document_metadata.assert_not_called()
    proc.paperless_client.update_document.assert_not_called()


def test_after_an_outage_the_queue_waits_for_the_next_poll(clients):
    api_call = _api_call(clients, "anthropic")
    api_call.side_effect = _ANTHROPIC_NO_CREDIT
    _processor("anthropic", doc_id=1).process()
    calls_after_outage = api_call.call_count

    held_back = _processor("anthropic", doc_id=2)
    assert held_back.process() is None

    assert api_call.call_count == calls_after_outage
    held_back.paperless_client.get_document.assert_not_called()

    # POLL_INTERVAL is 15 seconds; a minute on, the next document is tried.
    a_minute_on = time.monotonic() + 60
    with patch("common.llm.time.monotonic", return_value=a_minute_on):
        _processor("anthropic", doc_id=3).process()
    assert api_call.call_count > calls_after_outage
