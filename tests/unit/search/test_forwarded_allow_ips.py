"""``SEARCH_FORWARDED_ALLOW_IPS``: the trusted-proxy default and its wiring.

The default trusts loopback and the private ranges, so a reverse proxy on the
same host or Docker network can set ``X-Forwarded-For``/``-Proto`` while a
client whose public address reaches the port cannot. ``"*"`` stays available as an
explicit opt-in, and ``main()`` warns about it at startup.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import structlog.testing
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from common.config._settings import DEFAULT_FORWARDED_ALLOW_IPS, build_settings

_SPOOFED_HEADERS = {"X-Forwarded-For": "198.51.100.7", "X-Forwarded-Proto": "https"}
_WARNING_EVENT = "search_server.forwarded_allow_ips_trusts_everyone"


def _echo(request: Request) -> JSONResponse:
    """Report the client address and scheme the app sees."""
    client_host = request.client.host if request.client else None
    return JSONResponse({"client": client_host, "scheme": request.url.scheme})


def _seen_by_app(
    forwarded_allow_ips: str,
    *,
    peer: str,
    headers: dict[str, str] = _SPOOFED_HEADERS,
) -> dict[str, str]:
    """Return what the app sees for a forwarded request from *peer*.

    The app is wrapped by uvicorn itself, with the same ``proxy_headers`` and
    ``forwarded_allow_ips`` arguments ``search.api.main`` passes to
    ``uvicorn.run``, so this exercises the real trust decision.
    """
    config = uvicorn.Config(
        Starlette(routes=[Route("/", _echo)]),
        proxy_headers=True,
        forwarded_allow_ips=forwarded_allow_ips,
        log_config=None,
    )
    config.load()
    client = TestClient(config.loaded_app, client=(peer, 40000))
    payload: dict[str, str] = client.get("/", headers=headers).json()
    return payload


@pytest.mark.parametrize("peer", ["203.0.113.9", "8.8.8.8", "2001:db8::1"])
def test_default_ignores_forwarded_headers_from_a_public_peer(peer: str) -> None:
    """A client reaching the port directly cannot spoof its IP or the scheme."""
    seen = _seen_by_app(DEFAULT_FORWARDED_ALLOW_IPS, peer=peer)

    assert seen == {"client": peer, "scheme": "http"}


@pytest.mark.parametrize(
    "peer",
    [
        "127.0.0.1",
        "::1",
        "10.1.2.3",
        "172.18.0.2",  # a typical Docker bridge network address
        "192.168.1.10",
        "fd12:3456::2",
    ],
)
def test_default_honours_forwarded_headers_from_a_private_proxy(peer: str) -> None:
    """A proxy on the same host or a private network is trusted."""
    seen = _seen_by_app(DEFAULT_FORWARDED_ALLOW_IPS, peer=peer)

    assert seen == {"client": "198.51.100.7", "scheme": "https"}


def test_explicit_star_honours_forwarded_headers_from_any_peer() -> None:
    """``"*"`` remains a working opt-in that trusts even a public peer."""
    seen = _seen_by_app("*", peer="203.0.113.9")

    assert seen == {"client": "198.51.100.7", "scheme": "https"}


_MULTI_HOP_HEADERS = {
    # The client, then a public CDN edge appended by a proxy on the Docker network.
    "X-Forwarded-For": "203.0.113.5, 104.16.0.1",
    "X-Forwarded-Proto": "https",
}


def test_default_takes_the_right_most_untrusted_hop_as_the_client() -> None:
    """An unlisted upstream hop (e.g. a CDN edge) is recorded, not the client.

    With an explicit list uvicorn walks ``X-Forwarded-For`` right to left and
    stops at the first untrusted entry, so a forged left-most entry is never
    honoured but every real proxy hop has to be listed.
    """
    seen = _seen_by_app(
        DEFAULT_FORWARDED_ALLOW_IPS, peer="172.18.0.2", headers=_MULTI_HOP_HEADERS
    )

    assert seen == {"client": "104.16.0.1", "scheme": "https"}


def test_listing_the_upstream_hop_recovers_the_client() -> None:
    """Adding the CDN's range to the list yields the real client again."""
    seen = _seen_by_app(
        f"{DEFAULT_FORWARDED_ALLOW_IPS},104.16.0.0/13",
        peer="172.18.0.2",
        headers=_MULTI_HOP_HEADERS,
    )

    assert seen == {"client": "203.0.113.5", "scheme": "https"}


def test_explicit_star_takes_the_left_most_hop_as_the_client() -> None:
    """``"*"`` trusts the left-most entry, which a client can forge."""
    seen = _seen_by_app("*", peer="172.18.0.2", headers=_MULTI_HOP_HEADERS)

    assert seen == {"client": "203.0.113.5", "scheme": "https"}


def test_blank_trusts_no_proxy() -> None:
    """Blank trusts nobody, not even loopback."""
    seen = _seen_by_app("", peer="127.0.0.1")

    assert seen == {"client": "127.0.0.1", "scheme": "http"}


_MINIMAL_ENV = {"PAPERLESS_TOKEN": "test-token", "OPENAI_API_KEY": "test-api-key"}


def _run_main(
    forwarded_allow_ips: str | None,
) -> tuple[MagicMock, list[dict[str, Any]]]:
    """Run ``search.api.main`` on real settings built with *forwarded_allow_ips*.

    ``None`` leaves the key unset so the built-in default applies. Returns the
    mocked ``uvicorn.run`` and the captured log events.
    """
    from search.api import main

    env = dict(_MINIMAL_ENV)
    if forwarded_allow_ips is not None:
        env["SEARCH_FORWARDED_ALLOW_IPS"] = forwarded_allow_ips
    settings = build_settings(env)
    with (
        patch("common.bootstrap.bootstrap_process", return_value=settings),
        patch("search.api.create_app"),
        patch("search.api.uvicorn.run") as mock_run,
        structlog.testing.capture_logs() as logs,
    ):
        main()
    return mock_run, logs


def test_main_passes_the_default_to_uvicorn() -> None:
    """With the key unset, uvicorn gets the private-range default."""
    mock_run, _ = _run_main(None)

    kwargs = mock_run.call_args.kwargs
    assert kwargs["proxy_headers"] is True
    assert kwargs["forwarded_allow_ips"] == DEFAULT_FORWARDED_ALLOW_IPS


def test_main_passes_an_explicit_value_to_uvicorn() -> None:
    """An explicit value reaches uvicorn unchanged."""
    mock_run, _ = _run_main("10.0.0.5")

    assert mock_run.call_args.kwargs["forwarded_allow_ips"] == "10.0.0.5"


def test_main_warns_when_every_proxy_is_trusted() -> None:
    """An explicit ``"*"`` logs a startup warning explaining the risk."""
    _, logs = _run_main("*")

    warnings = [e for e in logs if e["event"] == _WARNING_EVENT]
    assert len(warnings) == 1
    assert warnings[0]["log_level"] == "warning"
    assert "spoof" in str(warnings[0]["message"])
    assert "sign-in limit" in str(warnings[0]["message"])


@pytest.mark.parametrize("value", [None, DEFAULT_FORWARDED_ALLOW_IPS, "10.0.0.5", ""])
def test_main_does_not_warn_for_a_restricted_value(value: str | None) -> None:
    """Only the trust-everyone value warns."""
    _, logs = _run_main(value)

    assert all(e["event"] != _WARNING_EVENT for e in logs)
