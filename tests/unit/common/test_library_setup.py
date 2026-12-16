"""Tests for common.library_setup (per-provider chat client registry)."""

from __future__ import annotations

import ssl
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

import common.library_setup as library_setup
from common.library_setup import setup_libraries


def _make_settings(
    api_key: str = "sk-test",
    base_url: str | None = None,
) -> MagicMock:
    """setup_libraries reads only these four; LLM_PROVIDER is just a per-step seed."""
    s = MagicMock()
    s.OPENAI_API_KEY = api_key
    s.OLLAMA_BASE_URL = base_url
    s.REQUEST_TIMEOUT = 180
    s.SELF_HOSTED_TLS_MIN_VERSION = "1.2"
    return s


@pytest.fixture(autouse=True)
def _reset_client_registry():
    """Reset the module-level per-provider client registry after each test."""
    import common.llm as llm_mod

    orig = dict(llm_mod._openai_holder._clients)
    yield
    llm_mod._openai_holder._clients = dict(orig)


@pytest.fixture(autouse=True)
def _reset_library_setup_module_state():
    """Reset the active-httpx-clients list and the atexit flag after each test."""
    saved_clients = library_setup._active_http_clients
    saved_atexit = library_setup._atexit_registered
    library_setup._active_http_clients = []
    library_setup._atexit_registered = False
    yield
    library_setup._active_http_clients = saved_clients
    library_setup._atexit_registered = saved_atexit


class TestPillowConfig:
    def test_max_image_pixels_keeps_bomb_guard_with_generous_cap(self):
        settings = _make_settings()
        original = Image.MAX_IMAGE_PIXELS
        try:
            Image.MAX_IMAGE_PIXELS = None  # disables the decompression-bomb guard
            setup_libraries(settings)
            assert Image.MAX_IMAGE_PIXELS == library_setup._MAX_IMAGE_PIXELS
        finally:
            Image.MAX_IMAGE_PIXELS = original


class TestOpenAIProvider:
    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.atexit.register")
    def test_openai_client_built_when_key_configured(
        self, mock_register, mock_openai_cls
    ):
        import common.llm as llm_mod

        settings = _make_settings(api_key="sk-my-key", base_url=None)
        setup_libraries(settings)

        call_kwargs = mock_openai_cls.call_args.kwargs
        assert call_kwargs["api_key"] == "sk-my-key"
        assert call_kwargs["base_url"] is None
        # Every chat call is bounded by REQUEST_TIMEOUT so a stalled provider
        # cannot hang a search for the SDK's ~600s default × retries.
        assert call_kwargs["timeout"] == 180
        assert call_kwargs["max_retries"] == 0
        assert llm_mod._openai_holder.is_ready("openai")
        # No Ollama connection → that slot stays empty.
        assert not llm_mod._openai_holder.is_ready("ollama")

    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.atexit.register")
    def test_openai_slot_cleared_when_no_key(self, mock_register, mock_openai_cls):
        import common.llm as llm_mod

        # Pre-seed the openai slot, then a fully-local reconfigure must clear it.
        llm_mod._openai_holder.init("openai", MagicMock())
        settings = _make_settings(api_key="", base_url="http://ollama:11434/v1/")
        setup_libraries(settings)
        assert not llm_mod._openai_holder.is_ready("openai")


class TestOllamaProvider:
    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.atexit.register")
    def test_ollama_client_built_when_base_url_configured(
        self, mock_register, mock_openai_cls
    ):
        import common.llm as llm_mod

        # api_key="" so only the Ollama slot is built → call_args is the Ollama call.
        settings = _make_settings(api_key="", base_url="http://ollama:11434/v1/")
        setup_libraries(settings)

        call_kwargs = mock_openai_cls.call_args.kwargs
        assert call_kwargs["base_url"] == "http://ollama:11434/v1/"
        assert call_kwargs["api_key"] == "dummy"
        assert call_kwargs["max_retries"] == 0
        assert llm_mod._openai_holder.is_ready("ollama")
        assert not llm_mod._openai_holder.is_ready("openai")


class TestBothProviders:
    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.httpx2.Client")
    @patch("common.library_setup.atexit.register")
    def test_both_clients_built_when_both_connections_configured(
        self, mock_register, mock_client_cls, mock_openai_cls
    ):
        """A deployment with steps on both providers builds both slots."""
        import common.llm as llm_mod

        mock_client_cls.side_effect = [
            MagicMock(name="openai_http"),
            MagicMock(name="ollama_http"),
        ]
        settings = _make_settings(api_key="sk-x", base_url="http://ollama:11434/v1/")
        setup_libraries(settings)

        assert llm_mod._openai_holder.is_ready("openai")
        assert llm_mod._openai_holder.is_ready("ollama")
        assert mock_openai_cls.call_count == 2
        assert len(library_setup._active_http_clients) == 2


class TestHttpxClientAndCleanup:
    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.httpx2.Client")
    @patch("common.library_setup.atexit.register")
    def test_httpx_client_created_and_registered_once(
        self, mock_register, mock_client_cls, mock_openai_cls
    ):
        mock_http = MagicMock()
        mock_client_cls.return_value = mock_http
        settings = _make_settings()  # openai-only
        setup_libraries(settings)
        mock_client_cls.assert_called_once()
        assert mock_client_cls.call_args.kwargs["trust_env"] is False
        assert isinstance(mock_client_cls.call_args.kwargs["verify"], ssl.SSLContext)
        assert mock_openai_cls.call_args.kwargs["http_client"] is mock_http
        # Registering the module function rather than a client's .close means
        # exit closes whichever clients are active, not ones a hot-reload replaced.
        # Other libraries register their own exit hooks on first use (certifi
        # does while the TLS context is built), so count only ours.
        registered = [c.args[0] for c in mock_register.call_args_list]
        assert registered.count(library_setup._close_active_http_clients) == 1

    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.httpx2.Client")
    @patch("common.library_setup.atexit.register")
    def test_hot_reload_closes_the_previous_clients_and_replaces_them(
        self, mock_register, mock_client_cls, mock_openai_cls
    ):
        """Otherwise every hot reload leaks an httpx client."""
        first_http = MagicMock(name="first_httpx_client")
        second_http = MagicMock(name="second_httpx_client")
        mock_client_cls.side_effect = [first_http, second_http]

        settings = _make_settings()  # openai-only → one client per call
        setup_libraries(settings)
        setup_libraries(settings)

        first_http.close.assert_called_once()
        assert library_setup._active_http_clients == [second_http]
        registered = [c.args[0] for c in mock_register.call_args_list]
        assert registered.count(library_setup._close_active_http_clients) == 1

    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.httpx2.Client")
    @patch("common.library_setup.atexit.register")
    def test_atexit_callback_closes_the_currently_active_clients(
        self, mock_register, mock_client_cls, mock_openai_cls
    ):
        first_http = MagicMock(name="first_httpx_client")
        second_http = MagicMock(name="second_httpx_client")
        mock_client_cls.side_effect = [first_http, second_http]

        settings = _make_settings()
        setup_libraries(settings)
        setup_libraries(settings)

        # Simulate process exit: invoke the registered atexit callback. It must
        # close whichever client is active *now*, not the original one.
        callback = mock_register.call_args.args[0]
        callback()
        second_http.close.assert_called_once()


class TestTlsPolicy:
    """Each provider's httpx client gets its provider's TLS floor."""

    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.httpx2.Client")
    @patch("common.library_setup.atexit.register")
    def test_openai_client_requires_tls_1_3(
        self, mock_register, mock_client_cls, mock_openai_cls
    ):
        setup_libraries(_make_settings())

        verify = mock_client_cls.call_args.kwargs["verify"]
        assert verify.minimum_version == ssl.TLSVersion.TLSv1_3

    @pytest.mark.parametrize(
        ("setting", "expected"),
        [("1.2", ssl.TLSVersion.TLSv1_2), ("1.3", ssl.TLSVersion.TLSv1_3)],
    )
    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.httpx2.Client")
    @patch("common.library_setup.atexit.register")
    def test_ollama_client_follows_the_self_hosted_floor(
        self, mock_register, mock_client_cls, mock_openai_cls, setting, expected
    ):
        settings = _make_settings(api_key="", base_url="https://ollama:11434/v1/")
        settings.SELF_HOSTED_TLS_MIN_VERSION = setting
        setup_libraries(settings)

        kwargs = mock_client_cls.call_args.kwargs
        assert kwargs["trust_env"] is False
        assert kwargs["verify"].minimum_version == expected

    @patch("common.library_setup.openai.OpenAI")
    @patch("common.library_setup.httpx2.Client")
    @patch("common.library_setup.atexit.register")
    def test_contexts_ignore_ssl_cert_file_like_the_trust_env_false_client(
        self, mock_register, mock_client_cls, mock_openai_cls
    ):
        """These clients ran with trust_env=False, so SSL_CERT_FILE never applied."""
        with patch("common.tls.httpx.create_ssl_context") as mock_create:
            mock_create.return_value = ssl.create_default_context()
            setup_libraries(
                _make_settings(api_key="sk-x", base_url="http://ollama:11434/v1/")
            )

        assert [c.kwargs["trust_env"] for c in mock_create.call_args_list] == [
            False,
            False,
        ]


class TestAnthropicProvider:
    def _settings(
        self,
        *,
        step_provider: str,
        key: str = "sk-ant-x",
        notes_provider: str = "openai",
    ) -> MagicMock:
        settings = _make_settings(api_key="", base_url=None)
        settings.ANTHROPIC_API_KEY = key
        settings.OCR_PROVIDER = "openai"
        settings.CLASSIFY_PROVIDER = "openai"
        settings.SEARCH_PLANNER_PROVIDER = "openai"
        settings.SEARCH_JUDGE_PROVIDER = "openai"
        settings.SEARCH_ANSWER_PROVIDER = step_provider
        settings.SEARCH_READER_PROVIDER = "openai"
        settings.SEARCH_NOTES_PROVIDER = notes_provider
        return settings

    @patch("common.library_setup.build_anthropic_client")
    @patch("common.library_setup.atexit.register")
    def test_a_step_on_anthropic_builds_the_client_with_the_request_timeout(
        self, mock_register, mock_build
    ):
        import common.llm as llm_mod

        setup_libraries(self._settings(step_provider="anthropic"))

        mock_build.assert_called_once_with("sk-ant-x", timeout=180)
        assert llm_mod._openai_holder.get("anthropic") is mock_build.return_value

    @patch("common.library_setup.build_anthropic_client")
    @patch("common.library_setup.atexit.register")
    def test_a_notes_step_alone_on_anthropic_builds_the_client(
        self, mock_register, mock_build
    ):
        import common.llm as llm_mod

        setup_libraries(
            self._settings(step_provider="openai", notes_provider="anthropic")
        )

        assert llm_mod._openai_holder.get("anthropic") is mock_build.return_value

    @patch("common.library_setup.build_anthropic_client")
    @patch("common.library_setup.atexit.register")
    def test_a_hidden_judge_on_anthropic_builds_no_client(
        self, mock_register, mock_build
    ):
        settings = self._settings(step_provider="openai")
        settings.SEARCH_JUDGE_PROVIDER = "anthropic"

        setup_libraries(settings)

        mock_build.assert_not_called()

    @patch("common.library_setup.build_anthropic_client")
    @patch("common.library_setup.atexit.register")
    def test_no_step_on_anthropic_builds_no_client_even_with_a_key(
        self, mock_register, mock_build
    ):
        import common.llm as llm_mod

        llm_mod._openai_holder.init("anthropic", MagicMock())
        setup_libraries(self._settings(step_provider="openai"))

        mock_build.assert_not_called()
        assert not llm_mod._openai_holder.is_ready("anthropic")

    @patch("common.library_setup.build_anthropic_client")
    @patch("common.library_setup.atexit.register")
    def test_hot_reload_closes_the_previous_anthropic_client(
        self, mock_register, mock_build
    ):
        first, second = MagicMock(name="first"), MagicMock(name="second")
        mock_build.side_effect = [first, second]
        settings = self._settings(step_provider="anthropic")

        setup_libraries(settings)
        setup_libraries(settings)

        first.close.assert_called_once()
        second.close.assert_not_called()
        assert library_setup._active_http_clients == [second]
