"""Tests for common.tls — the shared outbound TLS policy.

The handshake tests run a real HTTPS server on 127.0.0.1 with a certificate
signed by a throwaway private CA, so they prove both the protocol floor and
that CA trust (certifi, or ``SSL_CERT_FILE`` where it applied before) is
unchanged.
"""

from __future__ import annotations

import datetime as dt
import http.server
import ipaddress
import ssl
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from common import tls
from common.paperless import PaperlessClient
from tests.helpers.factories import make_settings

_CA_NAME = "paperless-ai test private CA"

# Proxy variables would route a trust_env=True client's loopback request
# through a proxy; the handshake tests must talk to the local server directly.
_PROXY_ENV_VARS = (
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "ALL_PROXY",
    "https_proxy",
    "http_proxy",
    "all_proxy",
)


@dataclass(frozen=True)
class _Pki:
    ca_file: Path
    cert_file: Path
    key_file: Path


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> _Pki:
    """A private CA and a server certificate for 127.0.0.1 signed by it."""
    directory = tmp_path_factory.mktemp("pki")
    now = dt.datetime.now(dt.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(_name(_CA_NAME))
        .issuer_name(_name(_CA_NAME))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    server_key = ec.generate_private_key(ec.SECP256R1())
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(_name("127.0.0.1"))
        .issuer_name(ca_cert.subject)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    pki = _Pki(
        ca_file=directory / "ca.pem",
        cert_file=directory / "server.pem",
        key_file=directory / "server.key",
    )
    pki.ca_file.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    pki.cert_file.write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
    pki.key_file.write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return pki


class _OkHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - the stdlib's handler name
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Keep the test output quiet."""


def _serve(server_context: ssl.SSLContext | None) -> Iterator[str]:
    """Serve :class:`_OkHandler` on 127.0.0.1; yield the base URL."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    scheme = "http"
    if server_context is not None:
        server.socket = server_context.wrap_socket(server.socket, server_side=True)
        scheme = "https"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"{scheme}://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _server_context(pki: _Pki, maximum: ssl.TLSVersion) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.maximum_version = maximum
    context.load_cert_chain(pki.cert_file, pki.key_file)
    return context


@pytest.fixture
def tls12_only_url(pki: _Pki) -> Iterator[str]:
    """An HTTPS server that cannot negotiate anything above TLS 1.2."""
    yield from _serve(_server_context(pki, ssl.TLSVersion.TLSv1_2))


@pytest.fixture
def tls13_url(pki: _Pki) -> Iterator[str]:
    """An HTTPS server that negotiates TLS 1.3."""
    yield from _serve(_server_context(pki, ssl.TLSVersion.TLSv1_3))


@pytest.fixture
def plain_http_url() -> Iterator[str]:
    yield from _serve(None)


@pytest.fixture
def no_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _PROXY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)


def _ca_subjects(context: ssl.SSLContext) -> list[str]:
    """The common names of the CA certificates loaded into *context*."""
    names = []
    for cert in context.get_ca_certs():
        for rdn in cert["subject"]:
            for key, value in rdn:
                if key == "commonName":
                    names.append(value)
    return names


def _get(url: str, context: ssl.SSLContext, *, trust_env: bool) -> httpx.Response:
    with httpx.Client(verify=context, trust_env=trust_env, timeout=10) as client:
        return client.get(url)


class TestContextConstruction:
    def test_openai_context_requires_tls_1_3_and_verifies(self) -> None:
        context = tls.openai_ssl_context(trust_env=False)

        assert context.minimum_version == ssl.TLSVersion.TLSv1_3
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True

    @pytest.mark.parametrize(
        ("setting", "expected"),
        [("1.2", ssl.TLSVersion.TLSv1_2), ("1.3", ssl.TLSVersion.TLSv1_3)],
    )
    def test_self_hosted_context_follows_the_setting(
        self, setting: str, expected: ssl.TLSVersion
    ) -> None:
        context = tls.self_hosted_ssl_context(setting, trust_env=False)

        assert context.minimum_version == expected
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True

    @pytest.mark.parametrize("bad", ["1.1", "1.0", "TLSv1.3", "", "1.4"])
    def test_self_hosted_context_rejects_an_unsupported_version(self, bad: str) -> None:
        with pytest.raises(ValueError, match="Unsupported"):
            tls.self_hosted_ssl_context(bad, trust_env=False)

    def test_key_exchange_groups_are_left_to_openssl(self) -> None:
        """Only the protocol floor changes; everything else is httpx's default."""
        baseline = httpx.create_ssl_context(trust_env=False)
        context = tls.openai_ssl_context(trust_env=False)

        assert context.options == baseline.options
        assert context.get_ciphers() == baseline.get_ciphers()

    def test_trust_env_is_passed_through_to_httpx(self) -> None:
        with patch("common.tls.httpx.create_ssl_context") as mock_create:
            mock_create.side_effect = lambda **_: ssl.create_default_context()
            tls.openai_ssl_context(trust_env=True)
            tls.self_hosted_ssl_context("1.2", trust_env=False)

        assert [c.kwargs for c in mock_create.call_args_list] == [
            {"trust_env": True},
            {"trust_env": False},
        ]


class TestCaTrust:
    """CA trust matches what httpx built before, per trust_env."""

    def test_trust_env_true_honours_ssl_cert_file(
        self, pki: _Pki, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_file))

        for context in (
            tls.openai_ssl_context(trust_env=True),
            tls.self_hosted_ssl_context("1.2", trust_env=True),
        ):
            assert _ca_subjects(context) == [_CA_NAME]

    def test_trust_env_false_ignores_ssl_cert_file_and_uses_certifi(
        self, pki: _Pki, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_file))

        context = tls.self_hosted_ssl_context("1.2", trust_env=False)

        subjects = _ca_subjects(context)
        assert _CA_NAME not in subjects
        assert len(subjects) > 50  # the certifi bundle

    def test_matches_httpx_default_ca_set(self, no_proxy_env: None) -> None:
        for trust_env in (True, False):
            expected = httpx.create_ssl_context(trust_env=trust_env).get_ca_certs()
            context = tls.self_hosted_ssl_context("1.2", trust_env=trust_env)
            assert context.get_ca_certs() == expected


class TestHandshake:
    def test_openai_context_refuses_a_tls_1_2_server(
        self,
        pki: _Pki,
        tls12_only_url: str,
        no_proxy_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_file))
        context = tls.openai_ssl_context(trust_env=True)

        with pytest.raises(httpx.ConnectError):
            _get(tls12_only_url, context, trust_env=True)

    def test_openai_context_accepts_a_tls_1_3_server(
        self,
        pki: _Pki,
        tls13_url: str,
        no_proxy_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_file))
        context = tls.openai_ssl_context(trust_env=True)

        assert _get(tls13_url, context, trust_env=True).status_code == 200

    def test_self_hosted_default_still_accepts_tls_1_2(
        self,
        pki: _Pki,
        tls12_only_url: str,
        no_proxy_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_file))
        context = tls.self_hosted_ssl_context("1.2", trust_env=True)

        assert _get(tls12_only_url, context, trust_env=True).status_code == 200

    def test_self_hosted_1_3_refuses_a_tls_1_2_server(
        self,
        pki: _Pki,
        tls12_only_url: str,
        no_proxy_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_file))
        context = tls.self_hosted_ssl_context("1.3", trust_env=True)

        with pytest.raises(httpx.ConnectError):
            _get(tls12_only_url, context, trust_env=True)

    def test_untrusted_ca_is_still_rejected(
        self, tls13_url: str, no_proxy_env: None
    ) -> None:
        """Without SSL_CERT_FILE the private CA is unknown: verification is on."""
        context = tls.self_hosted_ssl_context("1.2", trust_env=True)

        with pytest.raises(httpx.ConnectError):
            _get(tls13_url, context, trust_env=True)


class TestPaperlessClientTls:
    def test_private_ca_via_ssl_cert_file_keeps_working(
        self,
        pki: _Pki,
        tls12_only_url: str,
        no_proxy_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A self-hosted Paperless behind a private CA, trusted via SSL_CERT_FILE."""
        monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_file))
        client = PaperlessClient(make_settings(PAPERLESS_URL=tls12_only_url))
        try:
            assert client._client.get(tls12_only_url).status_code == 200
        finally:
            client.close()

    def test_floor_comes_from_the_setting(
        self,
        pki: _Pki,
        tls12_only_url: str,
        no_proxy_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SSL_CERT_FILE", str(pki.ca_file))
        client = PaperlessClient(
            make_settings(
                PAPERLESS_URL=tls12_only_url, SELF_HOSTED_TLS_MIN_VERSION="1.3"
            )
        )
        try:
            with pytest.raises(httpx.ConnectError):
                client._client.get(tls12_only_url)
        finally:
            client.close()

    def test_plain_http_is_unaffected(
        self, plain_http_url: str, no_proxy_env: None
    ) -> None:
        client = PaperlessClient(
            make_settings(
                PAPERLESS_URL=plain_http_url, SELF_HOSTED_TLS_MIN_VERSION="1.3"
            )
        )
        try:
            assert client._client.get(plain_http_url).status_code == 200
        finally:
            client.close()

    def test_client_keeps_its_other_options(self) -> None:
        with patch("common.paperless.httpx.Client") as mock_client_cls:
            PaperlessClient(make_settings(SELF_HOSTED_TLS_MIN_VERSION="1.3"))

        kwargs = mock_client_cls.call_args.kwargs
        assert kwargs["follow_redirects"] is True
        assert kwargs["timeout"] == 180
        assert kwargs["headers"] == {"Authorization": "Token test-token"}
        # trust_env is left at httpx's default (True), as before.
        assert "trust_env" not in kwargs
        assert kwargs["verify"].minimum_version == ssl.TLSVersion.TLSv1_3


class TestLogOpensslVersion:
    @pytest.mark.parametrize(
        ("version", "info"),
        [
            ("OpenSSL 3.5.0 8 Apr 2025", (3, 5, 0, 0, 15)),
            ("OpenSSL 3.6.1 27 Jan 2026", (3, 6, 1, 0, 15)),
            ("OpenSSL 4.0.0 1 Apr 2026", (4, 0, 0, 0, 15)),
        ],
    )
    def test_logs_version_without_warning_on_3_5_or_later(
        self, version: str, info: tuple[int, ...]
    ) -> None:
        with (
            patch.object(tls.ssl, "OPENSSL_VERSION", version),
            patch.object(tls.ssl, "OPENSSL_VERSION_INFO", info),
            patch.object(tls, "log") as mock_log,
        ):
            tls.log_openssl_version()

        mock_log.info.assert_called_once()
        assert mock_log.info.call_args.kwargs == {"openssl_version": version}
        mock_log.warning.assert_not_called()

    @pytest.mark.parametrize(
        ("version", "info"),
        [
            ("OpenSSL 3.0.13 30 Jan 2024", (3, 0, 0, 13, 15)),
            ("OpenSSL 3.4.1 11 Feb 2025", (3, 4, 0, 1, 15)),
            ("OpenSSL 1.1.1w 11 Sep 2023", (1, 1, 1, 23, 15)),
            ("LibreSSL 4.0.0", (4, 0, 0, 0, 0)),
        ],
    )
    def test_warns_without_hybrid_post_quantum_support(
        self, version: str, info: tuple[int, ...]
    ) -> None:
        with (
            patch.object(tls.ssl, "OPENSSL_VERSION", version),
            patch.object(tls.ssl, "OPENSSL_VERSION_INFO", info),
            patch.object(tls, "log") as mock_log,
        ):
            tls.log_openssl_version()

        mock_log.info.assert_called_once()
        mock_log.warning.assert_called_once()
        assert mock_log.warning.call_args.kwargs == {"openssl_version": version}
