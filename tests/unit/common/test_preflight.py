"""Tests for common.preflight."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import anthropic
import httpx2
import openai
import pytest
import structlog

from common.preflight import PreflightError, run_preflight_checks
from tests.helpers.factories import make_settings_obj


MODULE = "common.preflight"


def _patch_openai_client(mock_client):
    """Patch get_openai_client to return *mock_client*."""
    return patch(f"{MODULE}.get_openai_client", return_value=mock_client)


@pytest.fixture(autouse=True)
def _client_ready():
    """Default to a ready OpenAI client; individual tests override it."""
    with patch(f"{MODULE}.is_openai_client_ready", return_value=True):
        yield


class TestRunPreflightChecks:
    def test_all_checks_pass_no_exception(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            OCR_PROCESSING_TAG_ID=3,
            CLASSIFY_PRE_TAG_ID=4,
            CLASSIFY_POST_TAG_ID=5,
            CLASSIFY_PROCESSING_TAG_ID=6,
            ERROR_TAG_ID=7,
        )
        client = MagicMock()
        client.ping.return_value = None
        client.list_tags.return_value = [{"id": i} for i in range(1, 8)]

        mock_openai_client = MagicMock()
        mock_openai_client.models.list.return_value = []
        with _patch_openai_client(mock_openai_client):
            run_preflight_checks(settings, client)

    def test_paperless_unreachable_raises_preflight_error(self):
        settings = make_settings_obj()
        client = MagicMock()
        client.ping.side_effect = ConnectionError("connection refused")

        with pytest.raises(PreflightError, match="not reachable"):
            run_preflight_checks(settings, client)

    def test_tag_list_fetch_fails_logs_warning_continues(self):
        settings = make_settings_obj()
        client = MagicMock()
        client.ping.return_value = None
        client.list_tags.side_effect = OSError("API error")

        mock_openai_client = MagicMock()
        mock_openai_client.models.list.return_value = []
        with _patch_openai_client(mock_openai_client):
            run_preflight_checks(settings, client)

        client.list_tags.assert_called_once()

    def test_missing_tag_id_logs_warning(self):
        settings = make_settings_obj(
            PRE_TAG_ID=999,
            POST_TAG_ID=2,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PRE_TAG_ID=4,
            CLASSIFY_POST_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            ERROR_TAG_ID=None,
        )
        client = MagicMock()
        client.ping.return_value = None
        client.list_tags.return_value = [{"id": 2}, {"id": 4}]

        mock_openai_client = MagicMock()
        mock_openai_client.models.list.return_value = []
        with (
            patch(f"{MODULE}.log") as mock_log,
            _patch_openai_client(mock_openai_client),
        ):
            run_preflight_checks(settings, client)

        warning_calls = [
            c for c in mock_log.warning.call_args_list if "does not exist" in str(c)
        ]
        assert len(warning_calls) >= 1

    def test_none_tag_id_is_skipped(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PRE_TAG_ID=3,
            CLASSIFY_POST_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            ERROR_TAG_ID=None,
        )
        client = MagicMock()
        client.ping.return_value = None
        client.list_tags.return_value = [{"id": 1}, {"id": 2}, {"id": 3}]

        mock_openai_client = MagicMock()
        mock_openai_client.models.list.return_value = []
        with (
            patch(f"{MODULE}.log") as mock_log,
            _patch_openai_client(mock_openai_client),
        ):
            run_preflight_checks(settings, client)

        warning_calls = [
            c for c in mock_log.warning.call_args_list if "does not exist" in str(c)
        ]
        assert len(warning_calls) == 0

    def test_llm_unreachable_logs_warning_does_not_raise(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PRE_TAG_ID=3,
            CLASSIFY_POST_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            ERROR_TAG_ID=None,
        )
        client = MagicMock()
        client.ping.return_value = None
        client.list_tags.return_value = [{"id": 1}, {"id": 2}, {"id": 3}]

        mock_openai_client = MagicMock()
        mock_openai_client.models.list.side_effect = OSError("LLM down")
        with _patch_openai_client(mock_openai_client):
            run_preflight_checks(settings, client)

    def test_llm_client_not_initialised_logs_warning(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PRE_TAG_ID=3,
            CLASSIFY_POST_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            ERROR_TAG_ID=None,
        )
        client = MagicMock()
        client.ping.return_value = None
        client.list_tags.return_value = [{"id": 1}, {"id": 2}, {"id": 3}]

        with patch(f"{MODULE}.is_openai_client_ready", return_value=False):
            run_preflight_checks(settings, client)


def test_llm_unreachable_log_names_the_error_without_its_message():
    settings = make_settings_obj(PRE_TAG_ID=None, POST_TAG_ID=None)
    client = MagicMock()
    client.list_tags.return_value = []
    openai_client = MagicMock()
    openai_client.models.list.side_effect = openai.APIConnectionError(
        message="SENTINEL", request=MagicMock()
    )

    with (
        _patch_openai_client(openai_client),
        structlog.testing.capture_logs() as captured,
    ):
        run_preflight_checks(settings, client)

    unreachable = [e for e in captured if "not reachable" in e["event"]]
    assert unreachable[0]["error"] == "APIConnectionError"
    assert "SENTINEL" not in repr(captured)


class TestAnthropicCheck:
    def _run(self, anthropic_client, *, ready=True):
        settings = make_settings_obj(PRE_TAG_ID=None, POST_TAG_ID=None)
        paperless = MagicMock()
        paperless.list_tags.return_value = []
        with (
            _patch_openai_client(MagicMock()),
            patch(f"{MODULE}.is_anthropic_client_ready", return_value=ready),
            patch(f"{MODULE}.get_anthropic_client", return_value=anthropic_client),
            structlog.testing.capture_logs() as captured,
        ):
            run_preflight_checks(settings, paperless)
        return captured

    def test_a_rejected_key_warns_without_its_message_and_does_not_stop_startup(
        self,
    ):
        anthropic_client = MagicMock()
        anthropic_client.models.list.side_effect = anthropic.AuthenticationError(
            "SENTINEL",
            response=httpx2.Response(
                401, request=httpx2.Request("GET", "https://api.anthropic.com/")
            ),
            body=None,
        )

        captured = self._run(anthropic_client)

        unreachable = [
            e for e in captured if "Anthropic API is not reachable" in e["event"]
        ]
        assert "AuthenticationError" in unreachable[0]["error"]
        assert "SENTINEL" not in repr(captured)

    def test_no_step_on_anthropic_means_no_anthropic_call(self):
        anthropic_client = MagicMock()

        self._run(anthropic_client, ready=False)

        anthropic_client.models.list.assert_not_called()
