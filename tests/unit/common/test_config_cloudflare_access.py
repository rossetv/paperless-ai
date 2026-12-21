"""Tests for the Cloudflare Access and MCP API key settings."""

from __future__ import annotations

import pytest

from common.config import BOOTSTRAP_KEYS, CONFIG_KEYS, Settings

_ENV = {"PAPERLESS_TOKEN": "tok-123", "OPENAI_API_KEY": "sk-test"}
_TEAM = "SEARCH_CF_ACCESS_TEAM_DOMAIN"
_AUD = "SEARCH_CF_ACCESS_AUDIENCES"
_MCP = "SEARCH_CF_ACCESS_MCP_AUDIENCES"


def _build(mocker, extra: dict[str, str]) -> Settings:
    mocker.patch.dict("os.environ", {**_ENV, **extra}, clear=True)
    return Settings.from_environment()


def test_unset_means_sso_off(mocker) -> None:
    s = _build(mocker, {})
    assert s.SEARCH_CF_ACCESS_ISSUER is None
    assert s.SEARCH_CF_ACCESS_AUDIENCES == ()
    assert s.SEARCH_CF_ACCESS_MCP_AUDIENCES == ()


@pytest.mark.parametrize(
    "team",
    [
        "example.cloudflareaccess.com",
        "https://example.cloudflareaccess.com",
        "https://example.cloudflareaccess.com/",
        "  Example.CloudflareAccess.com  ",
    ],
)
def test_team_domain_is_normalised_to_an_issuer(mocker, team) -> None:
    s = _build(mocker, {_TEAM: team, _AUD: "aud1"})
    assert s.SEARCH_CF_ACCESS_ISSUER == "https://example.cloudflareaccess.com"


def test_audiences_are_trimmed_and_blanks_dropped(mocker) -> None:
    s = _build(
        mocker,
        {_TEAM: "t.example.com", _AUD: " a1 ,, a2,", _MCP: "m1, ,m2"},
    )
    assert s.SEARCH_CF_ACCESS_AUDIENCES == ("a1", "a2")
    assert s.SEARCH_CF_ACCESS_MCP_AUDIENCES == ("m1", "m2")


@pytest.mark.parametrize(
    "team",
    [
        "http://example.cloudflareaccess.com",
        "example.cloudflareaccess.com:8443",
        "example.cloudflareaccess.com/path",
        "https://example.cloudflareaccess.com/path",
        "exa mple.com",
        "-bad.example.com",
        "a..b",
    ],
)
def test_team_domain_must_be_a_plain_host(mocker, team) -> None:
    with pytest.raises(ValueError, match=_TEAM):
        _build(mocker, {_TEAM: team, _AUD: "aud1"})


@pytest.mark.parametrize(
    ("extra", "names"),
    [
        ({_TEAM: "t.example.com"}, [_TEAM, _AUD]),
        ({_AUD: "aud1"}, [_AUD, _TEAM]),
        ({_MCP: "m1"}, [_MCP, _TEAM]),
        ({_TEAM: "t.example.com", _MCP: "m1"}, [_TEAM, _AUD]),
    ],
)
def test_a_half_configuration_is_refused_naming_what_is_missing(
    mocker, extra, names
) -> None:
    with pytest.raises(ValueError) as exc:
        _build(mocker, extra)
    for name in names:
        assert name in str(exc.value)
    assert "aud1" not in str(exc.value)
    assert "m1" not in str(exc.value)


def test_cloudflare_access_keys_are_environment_only() -> None:
    keys = {_TEAM, _AUD, _MCP}
    assert keys <= BOOTSTRAP_KEYS
    assert not keys & CONFIG_KEYS


def test_mcp_api_keys_default_off_and_is_a_stored_setting(mocker) -> None:
    assert _build(mocker, {}).SEARCH_MCP_API_KEYS_ENABLED is False
    assert (
        _build(
            mocker, {"SEARCH_MCP_API_KEYS_ENABLED": "true"}
        ).SEARCH_MCP_API_KEYS_ENABLED
        is True
    )
    assert "SEARCH_MCP_API_KEYS_ENABLED" in CONFIG_KEYS


def test_the_new_settings_do_not_change_the_cache_fingerprint() -> None:
    from search.cache import _FINGERPRINT_EXCLUDED

    assert {
        "SEARCH_CF_ACCESS_ISSUER",
        "SEARCH_CF_ACCESS_AUDIENCES",
        "SEARCH_CF_ACCESS_MCP_AUDIENCES",
        "SEARCH_MCP_API_KEYS_ENABLED",
    } <= _FINGERPRINT_EXCLUDED
