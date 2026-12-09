"""Tests for the plaintext-http:// guard on PAPERLESS_URL and OLLAMA_BASE_URL.

The Paperless token, and the document text sent to Ollama, must not cross the
public internet unencrypted, so ``http://`` is accepted only for hosts that
stay on a local or private network, unless ``ALLOW_INSECURE_HTTP`` is on.
"""

from __future__ import annotations

import ipaddress

import pytest
import structlog

from common.config import build_settings, check_url_transport
from common.config import _settings as settings_module
from common.config._parsers import _check_http_transport, _is_local_http_host

_SECRETS = {"PAPERLESS_TOKEN": "tok", "OPENAI_API_KEY": "sk-test"}

_ALLOWED = [
    # The shipped defaults.
    "http://paperless:8000",
    "http://localhost:11434/v1/",
    # Loopback.
    "http://127.0.0.1:8000",
    "http://127.8.9.10/",
    "http://[::1]:8000/",
    # RFC 1918, link-local and IPv6 unique-local / link-local.
    "http://10.0.0.1/",
    "http://172.16.0.1/",
    "http://172.31.255.255:8000/",
    "http://192.168.1.10:8000/",
    "http://169.254.1.1/",
    "http://[fc00::1]/",
    "http://[fd12:3456::1]:11434/v1/",
    "http://[fe80::1%25eth0]:8000/",
    "http://[::ffff:10.0.0.1]/",
    # Unspecified: connecting to it never leaves this host.
    "http://0.0.0.0:8000/",
    # Numeric shorthands the resolver turns into a loopback address.
    "http://2130706433/",
    "http://0x7f.1/",
    "http://127.1/",
    # Single-label names (Docker services), any case, with a root dot.
    "http://PAPERLESS:8000",
    "http://ollama:11434/v1/",
    "http://paperless.:8000",
    "http://LOCALHOST./",
    # Local suffixes.
    "http://nas.local/",
    "http://Paperless.LAN:8000/",
    "http://ollama.internal:11434/v1/",
    "http://box.home.arpa/",
    "http://app.localhost/",
    "http://bücher.lan/",
    # Userinfo does not move the host: this connects to 10.0.0.1.
    "http://evil.com@10.0.0.1/",
    # https:// is always fine, whatever the host.
    "https://paperless.example.com",
    "https://8.8.8.8/",
    "HTTPS://Evil.COM/",
]

_REFUSED = [
    "http://paperless.example.com",
    "http://example.com:8000/",
    "HTTP://Evil.COM/",
    "http://evil.com./",
    "http://8.8.8.8/",
    "http://[2001:4860:4860::8888]:8000/",
    "http://[::ffff:8.8.8.8]/",
    # A private-looking prefix is just another public name.
    "http://10.0.0.1.evil.com/",
    "http://localhost.evil.com/",
    "http://evil.local.com/",
    # A "%" is a zone-id separator only inside an IPv6 literal; after an IPv4
    # literal it is part of a dotted name under a public domain.
    "http://127.0.0.1%25.evil.com/",
    "http://10.0.0.1%25evil.com/",
    # Userinfo tricks that put the real host last.
    "http://10.0.0.1@evil.com/",
    "http://10.0.0.1:80@evil.com/",
    "http://10.0.0.1\\@evil.com/",
    # Next to RFC 1918, but outside it.
    "http://172.32.0.1/",
    # Documentation, benchmarking and CGNAT ranges are not a local network.
    "http://192.0.2.1/",
    "http://198.18.0.1/",
    "http://[2001:db8::1]/",
    "http://100.64.0.1/",
    # Numeric shorthands for public addresses (3627734734 = 216.58.214.206;
    # a leading zero is octal, so 010.0.0.1 is 8.0.0.1).
    "http://3627734734/",
    "http://010.0.0.1/",
    # Strict about a dotted-quad with a root dot: it is a name, not a literal.
    "http://10.0.0.1./",
    # No host at all.
    "http:///api/",
]


@pytest.mark.parametrize("url", _ALLOWED)
def test_allowed_urls_pass(url: str) -> None:
    assert _check_http_transport("PAPERLESS_URL", url, allow_insecure=False) is None


@pytest.mark.parametrize("url", _REFUSED)
def test_refused_urls_raise_naming_the_setting_and_override(url: str) -> None:
    with pytest.raises(ValueError) as excinfo:
        _check_http_transport("PAPERLESS_URL", url, allow_insecure=False)
    message = str(excinfo.value)
    assert "PAPERLESS_URL" in message
    assert "ALLOW_INSECURE_HTTP=true" in message
    assert "https://" in message


@pytest.mark.parametrize("url", _REFUSED)
def test_override_admits_refused_urls_and_reports_the_host(url: str) -> None:
    remote = _check_http_transport("PAPERLESS_URL", url, allow_insecure=True)
    assert remote is not None


def test_error_names_the_host_but_never_the_userinfo() -> None:
    with pytest.raises(ValueError) as excinfo:
        _check_http_transport(
            "PAPERLESS_URL", "http://admin:hunter2@evil.com/", allow_insecure=False
        )
    message = str(excinfo.value)
    assert "'evil.com'" in message
    assert "hunter2" not in message


def test_a_non_http_scheme_is_left_to_other_validation() -> None:
    assert (
        _check_http_transport("PAPERLESS_URL", "ftp://evil.com/", allow_insecure=False)
        is None
    )


def test_documentation_range_is_private_to_ipaddress_but_refused() -> None:
    """Why the guard does not use ``is_private``: it also covers ranges no
    deployment owns, such as TEST-NET-1."""
    assert ipaddress.ip_address("192.0.2.1").is_private
    assert not _is_local_http_host("192.0.2.1")


@pytest.mark.parametrize("host", ["", ".", "-"])
def test_degenerate_hosts(host: str) -> None:
    # "-" is a single label like any Docker service name; the others are empty.
    assert _is_local_http_host(host) is (host == "-")


class TestBuildSettings:
    @pytest.fixture(autouse=True)
    def _reset_warned(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings_module, "_insecure_http_warned", set())

    def test_defaults_build_and_override_is_off(self) -> None:
        s = build_settings({**_SECRETS, "LLM_PROVIDER": "ollama"})
        assert s.PAPERLESS_URL == "http://paperless:8000"
        assert s.OLLAMA_BASE_URL == "http://localhost:11434/v1/"
        assert s.ALLOW_INSECURE_HTTP is False

    def test_public_paperless_url_is_refused(self) -> None:
        with pytest.raises(ValueError, match="PAPERLESS_URL uses plaintext"):
            build_settings(
                {**_SECRETS, "PAPERLESS_URL": "http://paperless.example.com"}
            )

    def test_public_ollama_url_is_refused_while_ollama_is_used(self) -> None:
        with pytest.raises(ValueError, match="OLLAMA_BASE_URL uses plaintext"):
            build_settings(
                {
                    **_SECRETS,
                    "EMBEDDING_PROVIDER": "ollama",
                    "EMBEDDING_MODEL": "nomic-embed-text",
                    "OLLAMA_BASE_URL": "http://gpu.example.com:11434/v1/",
                }
            )

    def test_unused_public_ollama_url_does_not_block_startup(self) -> None:
        """An Ollama URL no step uses is never connected to, so an
        env-configured OpenAI deployment is not refused over it."""
        s = build_settings(
            {**_SECRETS, "OLLAMA_BASE_URL": "http://gpu.example.com:11434/v1/"}
        )
        assert s.OLLAMA_BASE_URL is None

    def test_public_url_is_not_checked_for_the_browser_link(self) -> None:
        s = build_settings(
            {**_SECRETS, "PAPERLESS_PUBLIC_URL": "http://docs.example.com"}
        )
        assert s.PAPERLESS_PUBLIC_URL == "http://docs.example.com"

    def test_override_accepts_and_warns_once_per_host(self) -> None:
        source = {
            **_SECRETS,
            "ALLOW_INSECURE_HTTP": "true",
            "PAPERLESS_URL": "http://paperless.example.com",
        }
        with structlog.testing.capture_logs() as captured:
            s = build_settings(source)
            build_settings(source)
        assert s.ALLOW_INSECURE_HTTP is True
        assert s.PAPERLESS_URL == "http://paperless.example.com"
        warnings = [
            e for e in captured if e["event"] == "common.config.insecure_http_allowed"
        ]
        assert len(warnings) == 1
        assert warnings[0]["log_level"] == "warning"
        assert warnings[0]["setting"] == "PAPERLESS_URL"
        assert warnings[0]["host"] == "paperless.example.com"

    def test_override_does_not_warn_for_a_local_url(self) -> None:
        with structlog.testing.capture_logs() as captured:
            build_settings({**_SECRETS, "ALLOW_INSECURE_HTTP": "true"})
        assert not [
            e for e in captured if e["event"] == "common.config.insecure_http_allowed"
        ]

    def test_invalid_override_value_raises(self) -> None:
        with pytest.raises(ValueError, match="ALLOW_INSECURE_HTTP must be a boolean"):
            build_settings({**_SECRETS, "ALLOW_INSECURE_HTTP": "maybe"})


class TestCheckUrlTransport:
    def test_blank_passes(self) -> None:
        check_url_transport({"OLLAMA_BASE_URL": "  "}, "OLLAMA_BASE_URL")
        check_url_transport({}, "OLLAMA_BASE_URL")

    def test_refuses_a_public_url(self) -> None:
        with pytest.raises(ValueError, match="OLLAMA_BASE_URL"):
            check_url_transport(
                {"OLLAMA_BASE_URL": "http://gpu.example.com/v1/"}, "OLLAMA_BASE_URL"
            )

    def test_honours_the_override_in_the_source(self) -> None:
        check_url_transport(
            {
                "OLLAMA_BASE_URL": "http://gpu.example.com/v1/",
                "ALLOW_INSECURE_HTTP": "yes",
            },
            "OLLAMA_BASE_URL",
        )
