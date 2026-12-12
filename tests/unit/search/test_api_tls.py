"""Native TLS for the search server: the startup check and the uvicorn wiring.

The PEM fixtures below are a throwaway self-signed ``localhost`` certificate
and keys generated for these tests only; they protect nothing.
"""

from __future__ import annotations

import ssl
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from search.api import _check_tls_files, main
from search.cookies import set_session_cookie

# Self-signed P-256 certificate for CN=localhost, valid until 2126.
_CERT_PEM = """\
-----BEGIN CERTIFICATE-----
MIIBgDCCASWgAwIBAgIUSLdGrhV5qTYDwzVsvV0ctpVQcCcwCgYIKoZIzj0EAwIw
FDESMBAGA1UEAwwJbG9jYWxob3N0MCAXDTI2MTIwOTE5MjQwOVoYDzIxMjYxMTE1
MTkyNDA5WjAUMRIwEAYDVQQDDAlsb2NhbGhvc3QwWTATBgcqhkjOPQIBBggqhkjO
PQMBBwNCAAT49XhjzJjdkaCCzbiM08Zfvp4zecSKVIZ3/To5BX9Hdl7sv1X8KDXd
Va9G8gYdewFfBNUJ4zV0/VA/unQjYispo1MwUTAdBgNVHQ4EFgQUN0q0D5V1TGND
SltZ5UK+5BCbJw4wHwYDVR0jBBgwFoAUN0q0D5V1TGNDSltZ5UK+5BCbJw4wDwYD
VR0TAQH/BAUwAwEB/zAKBggqhkjOPQQDAgNJADBGAiEAlaPe1UjjPYbRECe5xJeT
fMm8JwCdIK60FoWaicDoQIkCIQCaieWI8NtdJsYau+213ykuC5EdmOvlJTs6aS6y
vXg4wA==
-----END CERTIFICATE-----
"""

# The private key matching _CERT_PEM.
_KEY_PEM = """\
-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQgeoDP2efT/JPuQjf4
K75xTC5Rf+1+uJO8nQAYYGY24SuhRANCAAT49XhjzJjdkaCCzbiM08Zfvp4zecSK
VIZ3/To5BX9Hdl7sv1X8KDXdVa9G8gYdewFfBNUJ4zV0/VA/unQjYisp
-----END PRIVATE KEY-----
"""

# A valid key that does not match _CERT_PEM.
_OTHER_KEY_PEM = """\
-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQg36+Id5YndBEuxYJo
ozVeNE+EVh3gu+H6JkQMA04LJ9uhRANCAASTL135TQq6iisVCA8mqiuJROkODYdV
2BdCe9oJiZhlix1CRLUiz/QL4K+dhYX+tX36S0/Ba1eD0wjcq92lm5OH
-----END PRIVATE KEY-----
"""

# _KEY_PEM encrypted with a passphrase.
_ENCRYPTED_KEY_PEM = """\
-----BEGIN ENCRYPTED PRIVATE KEY-----
MIHsMFcGCSqGSIb3DQEFDTBKMCkGCSqGSIb3DQEFDDAcBAisMu4IeCRPdAICCAAw
DAYIKoZIhvcNAgkFADAdBglghkgBZQMEASoEEAgZpRMPWTiSCycrO/i/HDsEgZAm
L4mwDSGunxkqpQQEW7Jimhm7uQF+TyJdefLttgk2HT5gK0UmEnFGIxyw4fEDWGhX
zbTPVZGxNcRfEy6rYxeCYUsj787Mq0paUm9cyD2bt13cLfsq+nmsqjz5OkhnEgd3
2hYNLj0d0uapdqekC62dKCTYBzoWnvH1yZAbZwRD624SdJJrj6fhFN+xNxLQyO4=
-----END ENCRYPTED PRIVATE KEY-----
"""


def _write(tmp_path: Path, name: str, content: str) -> str:
    path = tmp_path / name
    path.write_text(content)
    return str(path)


def _tls_settings(cert: str | None, key: str | None) -> SimpleNamespace:
    return SimpleNamespace(SEARCH_TLS_CERT_FILE=cert, SEARCH_TLS_KEY_FILE=key)


class TestCheckTlsFiles:
    def test_unset_is_plain_http_and_touches_no_file(self) -> None:
        _check_tls_files(_tls_settings(None, None))

    def test_matching_pair_passes(self, tmp_path: Path) -> None:
        cert = _write(tmp_path, "cert.pem", _CERT_PEM)
        key = _write(tmp_path, "key.pem", _KEY_PEM)
        _check_tls_files(_tls_settings(cert, key))

    def test_missing_certificate_names_the_key(self, tmp_path: Path) -> None:
        key = _write(tmp_path, "key.pem", _KEY_PEM)
        missing = str(tmp_path / "absent.pem")
        with pytest.raises(ValueError, match="SEARCH_TLS_CERT_FILE .* cannot be read"):
            _check_tls_files(_tls_settings(missing, key))

    def test_unreadable_key_names_the_key(self, tmp_path: Path) -> None:
        cert = _write(tmp_path, "cert.pem", _CERT_PEM)
        # A directory cannot be opened as a file, even by root.
        with pytest.raises(ValueError, match="SEARCH_TLS_KEY_FILE .* cannot be read"):
            _check_tls_files(_tls_settings(cert, str(tmp_path)))

    def test_mismatched_key_is_rejected(self, tmp_path: Path) -> None:
        cert = _write(tmp_path, "cert.pem", _CERT_PEM)
        key = _write(tmp_path, "other.pem", _OTHER_KEY_PEM)
        with pytest.raises(ValueError, match="matching private key"):
            _check_tls_files(_tls_settings(cert, key))

    def test_non_pem_certificate_is_rejected(self, tmp_path: Path) -> None:
        cert = _write(tmp_path, "cert.pem", "not a certificate\n")
        key = _write(tmp_path, "key.pem", _KEY_PEM)
        with pytest.raises(ValueError, match="matching private key"):
            _check_tls_files(_tls_settings(cert, key))

    def test_encrypted_key_is_rejected_without_prompting(self, tmp_path: Path) -> None:
        """OpenSSL would otherwise block on a passphrase prompt at startup."""
        cert = _write(tmp_path, "cert.pem", _CERT_PEM)
        key = _write(tmp_path, "enc.pem", _ENCRYPTED_KEY_PEM)
        with pytest.raises(ValueError, match="SEARCH_TLS_KEY_FILE is encrypted"):
            _check_tls_files(_tls_settings(cert, key))


def _main_settings(cert: str | None, key: str | None) -> MagicMock:
    settings = MagicMock()
    settings.SEARCH_SERVER_HOST = "0.0.0.0"  # nosec B104 - test value
    settings.SEARCH_SERVER_PORT = 8443
    settings.SEARCH_FORWARDED_ALLOW_IPS = "10.0.0.0/8"
    settings.SEARCH_TLS_CERT_FILE = cert
    settings.SEARCH_TLS_KEY_FILE = key
    return settings


class TestMainUvicornWiring:
    def test_plain_http_passes_no_certificate(self) -> None:
        with (
            patch(
                "common.bootstrap.bootstrap_process",
                return_value=_main_settings(None, None),
            ),
            patch("search.api.create_app") as create_app,
            patch("search.api.uvicorn.run") as run,
        ):
            main()

        run.assert_called_once_with(
            create_app.return_value,
            host="0.0.0.0",  # nosec B104 - test value
            port=8443,
            proxy_headers=True,
            forwarded_allow_ips="10.0.0.0/8",
            ssl_certfile=None,
            ssl_keyfile=None,
            log_config=None,
        )

    def test_native_tls_passes_the_files_to_uvicorn(self, tmp_path: Path) -> None:
        cert = _write(tmp_path, "cert.pem", _CERT_PEM)
        key = _write(tmp_path, "key.pem", _KEY_PEM)
        with (
            patch(
                "common.bootstrap.bootstrap_process",
                return_value=_main_settings(cert, key),
            ),
            patch("search.api.create_app"),
            patch("search.api.uvicorn.run") as run,
        ):
            main()

        kwargs = run.call_args.kwargs
        assert kwargs["ssl_certfile"] == cert
        assert kwargs["ssl_keyfile"] == key
        # Native TLS must not drop the proxy-header handling.
        assert kwargs["proxy_headers"] is True
        assert kwargs["forwarded_allow_ips"] == "10.0.0.0/8"

    def test_bad_tls_files_exit_before_building_the_app(self, tmp_path: Path) -> None:
        cert = _write(tmp_path, "cert.pem", _CERT_PEM)
        missing = str(tmp_path / "absent.pem")
        with (
            patch(
                "common.bootstrap.bootstrap_process",
                return_value=_main_settings(cert, missing),
            ),
            patch("search.api.create_app") as create_app,
            patch("search.api.uvicorn.run") as run,
            pytest.raises(SystemExit) as exit_info,
        ):
            main()

        assert exit_info.value.code == 1
        create_app.assert_not_called()
        run.assert_not_called()


async def _login_like(request: Request) -> PlainTextResponse:
    """Set the session cookie exactly as the login route does."""
    response = PlainTextResponse(request.url.scheme)
    set_session_cookie(
        response,
        token="t",
        max_age=60,
        secure=request.url.scheme == "https",
    )
    return response


def test_native_tls_makes_the_scheme_https_so_the_cookie_is_secure(
    tmp_path: Path,
) -> None:
    """Under native TLS uvicorn reports ``https``, so ``Secure`` is still set.

    Runs a real uvicorn server with the same TLS and proxy-header options
    ``main()`` passes, and no ``X-Forwarded-Proto`` header from the client.
    """
    cert = _write(tmp_path, "cert.pem", _CERT_PEM)
    key = _write(tmp_path, "key.pem", _KEY_PEM)
    app = Starlette(routes=[Route("/", _login_like)])
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=0,
            proxy_headers=True,
            forwarded_allow_ips="*",
            ssl_certfile=cert,
            ssl_keyfile=key,
            log_level="warning",
            lifespan="off",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]

        # Trust the fixture certificate; it carries no SAN, so skip the name.
        context = ssl.create_default_context(cadata=_CERT_PEM)
        context.check_hostname = False
        with urllib.request.urlopen(  # nosec B310 - fixed https URL to a local test server
            f"https://127.0.0.1:{port}/", context=context, timeout=5
        ) as response:
            body = response.read()
            cookie = response.headers["set-cookie"]
    finally:
        server.should_exit = True
        thread.join(timeout=10)

    assert body == b"https"
    assert "Secure" in cookie
