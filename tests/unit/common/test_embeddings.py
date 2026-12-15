"""Tests for common.embeddings.EmbeddingClient."""

from __future__ import annotations

import ssl
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import httpx2
import openai
import pytest

from common.embeddings import EmbeddingClient, EmbeddingError
from tests.helpers.mocks import make_mock_embeddings


def _make_settings(
    *,
    max_retries: int = 3,
    max_retry_backoff: int = 0,
    embedding_model: str = "text-embedding-3-small",
    embedding_max_concurrent: int = 0,
    embedding_dimensions: int = 1536,
    openai_api_key: str = "sk-test",
    embedding_provider: str = "openai",
    ollama_base_url: str | None = "http://localhost:11434/v1/",
) -> MagicMock:
    settings = MagicMock()
    settings.MAX_RETRIES = max_retries
    settings.MAX_RETRY_BACKOFF_SECONDS = max_retry_backoff
    settings.EMBEDDING_MODEL = embedding_model
    settings.EMBEDDING_MAX_CONCURRENT = embedding_max_concurrent
    settings.EMBEDDING_DIMENSIONS = embedding_dimensions
    settings.OPENAI_API_KEY = openai_api_key
    settings.EMBEDDING_PROVIDER = embedding_provider
    settings.OLLAMA_BASE_URL = ollama_base_url
    settings.REQUEST_TIMEOUT = 180
    settings.SELF_HOSTED_TLS_MIN_VERSION = "1.2"
    return settings


@contextmanager
def _client_with(mock_openai: MagicMock) -> Iterator[None]:
    """Patch ``openai.OpenAI`` so EmbeddingClient builds *mock_openai*.

    EmbeddingClient builds its own client rather than reusing the shared
    singleton, so tests patch the constructor.
    """
    with patch("common.embeddings.openai.OpenAI", return_value=mock_openai):
        yield


class TestClientIsPinnedToOpenAI:
    def test_constructs_openai_client_with_configured_api_key(self) -> None:
        """The default provider: OPENAI_API_KEY and OpenAI's default base_url.

        Any drift here changes how production embeds against its live index.
        """
        settings = _make_settings(
            embedding_provider="openai", openai_api_key="sk-embeddings-key"
        )

        with patch("common.embeddings.openai.OpenAI") as mock_openai_cls:
            EmbeddingClient(settings)

        mock_openai_cls.assert_called_once()
        call = mock_openai_cls.call_args
        assert call.kwargs.get("api_key") == "sk-embeddings-key"
        # No base_url override — embeddings use OpenAI's default endpoint.
        assert "base_url" not in call.kwargs or call.kwargs["base_url"] is None


class TestClientUsesOllamaWhenProviderIsOllama:
    def test_constructs_client_against_ollama_base_url_with_placeholder_key(
        self,
    ) -> None:
        """Under ollama no chunk may leave the box, so OpenAI is never the target.

        Ollama ignores the API key, so a placeholder is sent.
        """
        settings = _make_settings(
            embedding_provider="ollama",
            ollama_base_url="http://localhost:11434/v1/",
            openai_api_key="",  # a fully-local box need not set it
        )

        with patch("common.embeddings.openai.OpenAI") as mock_openai_cls:
            EmbeddingClient(settings)

        mock_openai_cls.assert_called_once()
        call = mock_openai_cls.call_args
        assert call.kwargs.get("base_url") == "http://localhost:11434/v1/"
        # A non-empty placeholder key — the OpenAI key is never used here.
        assert call.kwargs.get("api_key") == "dummy"

    def test_custom_ollama_base_url_is_honoured(self) -> None:
        settings = _make_settings(
            embedding_provider="ollama",
            ollama_base_url="http://gpu:11434/v1/",
        )

        with patch("common.embeddings.openai.OpenAI") as mock_openai_cls:
            EmbeddingClient(settings)

        assert (
            mock_openai_cls.call_args.kwargs.get("base_url") == "http://gpu:11434/v1/"
        )


class TestTlsPolicy:
    """The embedding client's httpx client gets its provider's TLS context."""

    def test_openai_embeddings_require_tls_1_3(self) -> None:
        with (
            patch("common.embeddings.openai.OpenAI") as mock_openai_cls,
            patch("common.embeddings._EmbeddingHttpxClient") as mock_http_cls,
        ):
            EmbeddingClient(_make_settings(embedding_provider="openai"))

        kwargs = mock_http_cls.call_args.kwargs
        assert kwargs["verify"].minimum_version == ssl.TLSVersion.TLSv1_3
        assert kwargs["timeout"] == 180
        # The SDK's own default client trusts the environment; so does this one.
        assert "trust_env" not in kwargs
        assert mock_openai_cls.call_args.kwargs["http_client"] is (
            mock_http_cls.return_value
        )

    @pytest.mark.parametrize(
        ("setting", "expected"),
        [("1.2", ssl.TLSVersion.TLSv1_2), ("1.3", ssl.TLSVersion.TLSv1_3)],
    )
    def test_ollama_embeddings_follow_the_self_hosted_floor(
        self, setting: str, expected: ssl.TLSVersion
    ) -> None:
        settings = _make_settings(embedding_provider="ollama")
        settings.SELF_HOSTED_TLS_MIN_VERSION = setting
        with (
            patch("common.embeddings.openai.OpenAI"),
            patch("common.embeddings._EmbeddingHttpxClient") as mock_http_cls,
        ):
            EmbeddingClient(settings)

        assert mock_http_cls.call_args.kwargs["verify"].minimum_version == expected

    def test_ssl_cert_file_is_still_honoured(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The SDK's default client honoured SSL_CERT_FILE; the new one must too."""
        ca_file = tmp_path / "ca.pem"
        ca_file.write_bytes(_self_signed_ca_pem("embeddings private CA"))
        monkeypatch.setenv("SSL_CERT_FILE", str(ca_file))
        with (
            patch("common.embeddings.openai.OpenAI"),
            patch("common.embeddings._EmbeddingHttpxClient") as mock_http_cls,
        ):
            EmbeddingClient(_make_settings(embedding_provider="ollama"))

        subjects = [
            value
            for cert in mock_http_cls.call_args.kwargs["verify"].get_ca_certs()
            for rdn in cert["subject"]
            for key, value in rdn
            if key == "commonName"
        ]
        assert subjects == ["embeddings private CA"]

    def test_real_client_keeps_sdk_defaults(self) -> None:
        client = EmbeddingClient(_make_settings(embedding_provider="openai"))
        try:
            http_client = client._client._client
            assert http_client.follow_redirects is True
            assert http_client.timeout == httpx2.Timeout(180)
        finally:
            client.close()
        assert http_client.is_closed

    def test_http_client_closes_when_garbage_collected(self) -> None:
        """As with the SDK's own client, a dropped pool is closed, not leaked."""
        client = EmbeddingClient(_make_settings(embedding_provider="openai"))
        http_client = client._client._client
        assert not http_client.is_closed
        http_client.__del__()
        assert http_client.is_closed


def _self_signed_ca_pem(common_name: str) -> bytes:
    """A minimal self-signed CA certificate, PEM-encoded."""
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM)


class TestEmptyInput:
    def test_empty_sequence_returns_empty_list(self) -> None:
        settings = _make_settings()
        mock_openai = MagicMock()

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            result = client.embed([])

        assert result == []
        mock_openai.embeddings.create.assert_not_called()


class TestReturnOrder:
    def test_single_text_returns_one_vector(self) -> None:
        settings = _make_settings()
        mock_openai, _ = make_mock_embeddings(n=1, dimensions=4)

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            result = client.embed(["hello"])

        assert len(result) == 1

    def test_multiple_texts_preserves_input_order(self) -> None:
        settings = _make_settings()
        vec_a = [1.0, 0.0]
        vec_b = [0.0, 1.0]
        vec_c = [0.5, 0.5]
        mock_openai = make_mock_embeddings(vectors=[vec_a, vec_b, vec_c])[0]

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            result = client.embed(["a", "b", "c"])

        assert result == [vec_a, vec_b, vec_c]


class TestBatching:
    def test_exactly_one_batch_for_small_input(self) -> None:
        """96 is the per-request input cap."""
        settings = _make_settings()
        texts = [f"text {i}" for i in range(96)]
        mock_openai, _ = make_mock_embeddings(n=96, dimensions=2)

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            result = client.embed(texts)

        assert mock_openai.embeddings.create.call_count == 1
        assert len(result) == 96

    def test_97_inputs_split_into_two_requests(self) -> None:
        settings = _make_settings()
        texts = [f"text {i}" for i in range(97)]
        mock_openai, _ = make_mock_embeddings(n=97, dimensions=2)

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            result = client.embed(texts)

        assert mock_openai.embeddings.create.call_count == 2
        assert len(result) == 97

    def test_large_input_split_into_correct_number_of_batches(self) -> None:
        settings = _make_settings()
        texts = [f"text {i}" for i in range(200)]
        mock_openai, _ = make_mock_embeddings(n=200, dimensions=2)

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            result = client.embed(texts)

        assert mock_openai.embeddings.create.call_count == 3
        assert len(result) == 200

    def test_cross_batch_vectors_preserve_order(self) -> None:
        settings = _make_settings()
        # Build 100 distinct vectors that are recognisable by their first element.
        vectors = [[float(i), 0.0] for i in range(100)]
        mock_openai = make_mock_embeddings(vectors=vectors)[0]

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            texts = [f"text {i}" for i in range(100)]
            result = client.embed(texts)

        assert result == vectors


class TestRetry:
    @patch("common.retry._sleep_backoff")
    def test_transient_error_retried_then_succeeds(self, mock_sleep) -> None:
        settings = _make_settings(max_retries=3)
        vec = [1.0, 2.0]

        # Build a minimal success response manually so we control the vector.
        success_response = MagicMock()
        success_response.data = [MagicMock(embedding=vec, index=0)]

        mock_openai = MagicMock()
        mock_openai.embeddings.create.side_effect = [
            openai.APIConnectionError(request=MagicMock()),
            success_response,
        ]

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            result = client.embed(["hello"])

        assert result == [vec]
        assert mock_openai.embeddings.create.call_count == 2

    @patch("common.retry._sleep_backoff")
    def test_non_retryable_openai_error_raises_embedding_error(
        self, mock_sleep
    ) -> None:
        settings = _make_settings(max_retries=3)
        mock_openai = MagicMock()
        original = openai.BadRequestError(
            message="bad request",
            response=MagicMock(status_code=400),
            body=None,
        )
        mock_openai.embeddings.create.side_effect = original

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            with pytest.raises(EmbeddingError) as exc_info:
                client.embed(["hello"])

        # The original exception must be chained.
        assert exc_info.value.__cause__ is original

    @patch("common.retry._sleep_backoff")
    def test_programming_error_is_not_swallowed(self, mock_sleep) -> None:
        """A programming bug surfaces unmasked, not as a non-retryable API failure."""
        settings = _make_settings(max_retries=3)
        mock_openai = MagicMock()
        mock_openai.embeddings.create.side_effect = TypeError("not an API error")

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            with pytest.raises(TypeError):
                client.embed(["hello"])

    @patch("common.retry._sleep_backoff")
    def test_all_retries_exhausted_raises_retryable_exception(self, mock_sleep) -> None:
        settings = _make_settings(max_retries=2)
        mock_openai = MagicMock()
        mock_openai.embeddings.create.side_effect = openai.RateLimitError(
            message="rate limited",
            response=MagicMock(status_code=429),
            body=None,
        )

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            with pytest.raises(openai.RateLimitError):
                client.embed(["hello"])

        assert mock_openai.embeddings.create.call_count == 2


class TestConcurrencyGuard:
    def test_max_concurrent_zero_means_unbounded(self) -> None:
        settings = _make_settings(embedding_max_concurrent=0)
        mock_openai, _ = make_mock_embeddings(n=1, dimensions=2)

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)

        assert client._concurrency._semaphore is None

    def test_max_concurrent_positive_creates_semaphore(self) -> None:
        settings = _make_settings(embedding_max_concurrent=4)
        mock_openai, _ = make_mock_embeddings(n=1, dimensions=2)

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)

        assert client._concurrency._semaphore is not None

    def test_semaphore_1_serialises_concurrent_calls(self) -> None:
        """With EMBEDDING_MAX_CONCURRENT=1 two threads never overlap in the API call.

        release_gate holds the first call open until the second thread has
        started, maximising the overlap window if the semaphore were missing.
        """
        settings = _make_settings(embedding_max_concurrent=1)

        in_flight_peak = 0
        in_flight_current = 0
        counter_lock = threading.Lock()
        # Fires once thread_a is inside fake_create.
        thread_a_entered = threading.Event()
        # Fires to allow thread_a to return (after thread_b has tried to enter).
        release_gate = threading.Event()

        def fake_create(*, model: str, input: Sequence[str], **kwargs):  # type: ignore[override]
            nonlocal in_flight_current, in_flight_peak
            with counter_lock:
                in_flight_current += 1
                in_flight_peak = max(in_flight_peak, in_flight_current)
            thread_a_entered.set()
            release_gate.wait(timeout=5)
            with counter_lock:
                in_flight_current -= 1
            response = MagicMock()
            response.data = [
                MagicMock(embedding=[0.0], index=i) for i in range(len(input))
            ]
            return response

        mock_openai = MagicMock()
        mock_openai.embeddings.create.side_effect = fake_create

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)

        errors: list[Exception] = []

        def run_embed() -> None:
            try:
                client.embed(["text"])
            except Exception as exc:
                errors.append(exc)

        thread_a = threading.Thread(target=run_embed, name="embed-a", daemon=True)
        thread_b = threading.Thread(target=run_embed, name="embed-b", daemon=True)

        thread_a.start()
        # Wait for thread_a to be inside fake_create (semaphore held).
        thread_a_entered.wait(timeout=5)

        thread_b.start()
        # thread_b is now blocked on the semaphore; release thread_a so it can run.
        release_gate.set()

        thread_a.join(timeout=5)
        thread_b.join(timeout=5)

        assert not errors, f"Threads raised: {errors}"
        # Both threads ran fake_create, but never simultaneously.
        assert in_flight_peak == 1, (
            f"Expected peak of 1 concurrent call, saw peak={in_flight_peak}"
        )
        assert mock_openai.embeddings.create.call_count == 2


class TestModelPassthrough:
    def test_configured_model_sent_to_api(self) -> None:
        settings = _make_settings(embedding_model="text-embedding-3-large")
        mock_openai, _ = make_mock_embeddings(n=1, dimensions=2)

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            client.embed(["test text"])

        mock_openai.embeddings.create.assert_called_once()
        call_kwargs = mock_openai.embeddings.create.call_args
        assert call_kwargs.kwargs.get("model") == "text-embedding-3-large"


class TestDimensionsPassthrough:
    def test_configured_dimensions_sent_to_api(self) -> None:
        """Otherwise vectors come back at native width while meta records another."""
        settings = _make_settings(
            embedding_model="text-embedding-3-small",
            embedding_dimensions=512,
        )
        mock_openai, _ = make_mock_embeddings(n=1, dimensions=2)

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            client.embed(["test text"])

        mock_openai.embeddings.create.assert_called_once()
        call_kwargs = mock_openai.embeddings.create.call_args
        assert call_kwargs.kwargs.get("dimensions") == 512, (
            "EMBEDDING_DIMENSIONS must be forwarded to the API as the 'dimensions' kwarg"
        )


class TestBatchFailureDiagnostics:
    @patch("common.retry._sleep_backoff")
    def test_embedding_error_names_the_failing_batch_index(self, mock_sleep) -> None:
        """Naming the batch lets an operator locate the offending chunk window."""
        settings = _make_settings(max_retries=3)
        texts = [f"text {i}" for i in range(97)]  # 96 + 1 → two batches

        call_count = {"n": 0}

        def _create(*, model: str, input: list[str], **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                response = MagicMock()
                response.data = [
                    MagicMock(embedding=[0.0], index=i) for i in range(len(input))
                ]
                return response
            raise openai.BadRequestError(
                message="maximum context length exceeded",
                response=MagicMock(status_code=400),
                body=None,
            )

        mock_openai = MagicMock()
        mock_openai.embeddings.create.side_effect = _create

        with _client_with(mock_openai):
            client = EmbeddingClient(settings)
            with pytest.raises(EmbeddingError) as exc_info:
                client.embed(texts)

        assert "batch 1" in str(exc_info.value)


class TestOutOfCredit:
    def test_an_empty_account_reads_as_an_indexer_outage_after_one_call(
        self,
    ) -> None:
        """The indexer's probe still reports an outage, with no retry first."""
        from indexer.reconciler import embedding_failure

        mock_openai = MagicMock()
        mock_openai.embeddings.create.side_effect = openai.RateLimitError(
            message="You exceeded your current quota",
            response=MagicMock(status_code=429, headers={}),
            body={"code": "insufficient_quota"},
        )
        with _client_with(mock_openai):
            client = EmbeddingClient(_make_settings(max_retries=3))

        assert embedding_failure(client) is not None
        assert mock_openai.embeddings.create.call_count == 1
