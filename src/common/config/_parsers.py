"""Pure parsing and validation helpers for configuration values.

Each takes a string mapping and raises ``ValueError`` naming the variable on bad
input, so a misconfiguration fails at config-build time.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse, urlsplit

import httpx
import structlog

log = structlog.get_logger(__name__)

# Used when an Ollama provider is chosen and OLLAMA_BASE_URL is unset.
_DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434/v1/"


def _get_required_env(
    source: Mapping[str, str],
    var_name: str,
    missing: dict[str, str],
    *,
    placeholder: str,
    needed_by: Sequence[str] = (),
) -> str:
    """Return *var_name* from *source*, or *placeholder* when it is unset.

    An unset *var_name* is recorded in *missing* with the message that names
    it, for the caller to raise or report. Blank counts as unset: a secret
    saved as ``""`` through the Settings API must be caught here, not
    discovered when Paperless answers 401.
    """
    value = source.get(var_name)
    if value is not None and value.strip():
        return value
    reason = f" (needed by {', '.join(needed_by)})" if needed_by else ""
    missing[var_name] = (
        f"Required environment variable '{var_name}' is not set{reason}."
    )
    return placeholder


def _get_str_env(source: Mapping[str, str], var_name: str, default: str) -> str:
    """Return *var_name* stripped, falling back to *default* when unset or blank.

    A blank value such as ``LOG_FORMAT=`` in a compose file means "not set",
    not an empty string that breaks at use.
    """
    value = source.get(var_name)
    if value is None or not value.strip():
        return default
    return value.strip()


def _get_int_env(source: Mapping[str, str], var_name: str, default: int) -> int:
    """Parse *var_name* from *source* as an integer, falling back to *default*.

    Blank also falls back: the Settings UI saves a cleared numeric field as
    ``""``, which must mean "use the default", not crash the next hot-reload.
    """
    raw = source.get(var_name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{var_name} must be an integer, got {raw!r}.") from exc


def _get_optional_int_env(
    source: Mapping[str, str], var_name: str, default: int | None = None
) -> int | None:
    """Parse *var_name* from *source* as an integer, returning *default* when
    unset or blank."""
    raw = source.get(var_name)
    if raw is None:
        return default
    raw = raw.strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{var_name} must be an integer, got {raw!r}.") from exc


def _get_optional_positive_int_env(
    source: Mapping[str, str], var_name: str, default: int | None = None
) -> int | None:
    """Like :func:`_get_optional_int_env`, but maps a non-positive value to None."""
    value = _get_optional_int_env(source, var_name, default)
    if value is not None and value <= 0:
        return None
    return value


def _get_csv_env(
    source: Mapping[str, str],
    var_name: str,
    default: list[str],
    *,
    require_non_empty: bool = False,
) -> list[str]:
    """Parse a comma-separated value from *source*, falling back to *default*.

    When *require_non_empty* is ``True`` (model lists), a blank value counts as
    unset and gives *default*, while a value such as ``","`` that is set but
    yields no items raises ``ValueError``.
    """
    value = source.get(var_name)
    if value is None or (require_non_empty and not value.strip()):
        return [item for item in default if item]
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if require_non_empty and not parts:
        raise ValueError(f"{var_name} must contain at least one model name.")
    return parts


def _get_bool_env(source: Mapping[str, str], var_name: str, default: bool) -> bool:
    """Parse *var_name* from *source* as a boolean, falling back to *default*.

    Blank also falls back. A blank such as ``STALE_LOCK_RECOVERY=`` in a compose
    file is seeded verbatim into the config table, and rejecting it would fail
    every boot and every Settings save, leaving no way to fix it from the UI.
    """
    value = source.get(var_name)
    if value is None or not value.strip():
        return default
    value = value.strip().lower()
    if value in ("1", "true", "yes", "y", "on"):
        return True
    if value in ("0", "false", "no", "n", "off"):
        return False
    raise ValueError(f"{var_name} must be a boolean value.")


def _get_float_env(source: Mapping[str, str], var_name: str, default: float) -> float:
    """Parse *var_name* from *source* as a float, falling back to *default*.

    Blank falls back; a non-numeric value raises rather than silently
    defaulting.
    """
    raw = source.get(var_name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{var_name} must be a number, got {raw!r}.") from exc


def _require_at_least_one(
    var_name: str, value: int, minimum: int = 1, maximum: int | None = None
) -> int:
    """Return *value*, raising a contextful ``ValueError`` outside its bounds."""
    if value < minimum:
        raise ValueError(f"{var_name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{var_name} must be <= {maximum}")
    return value


_STEP_PROVIDER_CHOICES: tuple[str, ...] = ("openai", "ollama", "anthropic")


def _resolve_llm_provider(
    source: Mapping[str, str],
) -> Literal["openai", "ollama", "anthropic"]:
    """Resolve and validate ``LLM_PROVIDER`` (defaults to ``openai``)."""
    provider = _get_str_env(source, "LLM_PROVIDER", "openai")
    if provider not in _STEP_PROVIDER_CHOICES:
        raise ValueError("LLM_PROVIDER must be 'openai', 'ollama' or 'anthropic'")
    # Validated above; mypy cannot narrow `str` to the Literal.
    return provider  # type: ignore[return-value]


def _resolve_embedding_provider(
    source: Mapping[str, str],
) -> Literal["openai", "ollama"]:
    """Resolve and validate ``EMBEDDING_PROVIDER`` (defaults to ``openai``).

    Independent of ``LLM_PROVIDER``, so switching the chat provider never moves
    the embedding space and never forces a re-embed. Blank means ``openai``.
    """
    raw = source.get("EMBEDDING_PROVIDER")
    if raw is None or not raw.strip():
        return "openai"
    provider = raw.strip()
    if provider == "anthropic":
        raise ValueError(
            "EMBEDDING_PROVIDER must be 'openai' or 'ollama': Anthropic offers "
            "no embeddings model"
        )
    if provider not in ("openai", "ollama"):
        raise ValueError("EMBEDDING_PROVIDER must be 'openai' or 'ollama'")
    # Validated above; mypy cannot narrow `str` to the Literal.
    return provider  # type: ignore[return-value]


def _resolve_step_provider(
    source: Mapping[str, str],
    key: str,
    default: Literal["openai", "ollama", "anthropic"],
) -> Literal["openai", "ollama", "anthropic"]:
    """Resolve a per-step provider key (``OCR_PROVIDER``, ``CLASSIFY_PROVIDER``,
    ``SEARCH_PLANNER_PROVIDER`` / ``_ANSWER_`` / ``_READER_`` / ``_NOTES_``).

    Blank resolves to *default*, which callers seed from ``LLM_PROVIDER`` (the
    reader and the notes from the answer step), so a deployment that set only
    ``LLM_PROVIDER`` behaves the same.
    """
    raw = source.get(key)
    if raw is None or not raw.strip():
        return default
    provider = raw.strip()
    if provider not in _STEP_PROVIDER_CHOICES:
        raise ValueError(f"{key} must be 'openai', 'ollama' or 'anthropic'")
    # Validated above; mypy cannot narrow `str` to the Literal.
    return provider  # type: ignore[return-value]


def _resolve_log_format(source: Mapping[str, str]) -> Literal["json", "console"]:
    """Resolve and validate ``LOG_FORMAT`` (defaults to ``console``)."""
    log_format = _get_str_env(source, "LOG_FORMAT", "console")
    if log_format not in ("json", "console"):
        raise ValueError("LOG_FORMAT must be 'json' or 'console'")
    # Validated above; mypy cannot narrow `str` to the Literal.
    return log_format  # type: ignore[return-value]


def _resolve_self_hosted_tls_min_version(
    source: Mapping[str, str],
) -> Literal["1.2", "1.3"]:
    """Resolve and validate ``SELF_HOSTED_TLS_MIN_VERSION`` (defaults to ``1.2``)."""
    version = _get_str_env(source, "SELF_HOSTED_TLS_MIN_VERSION", "1.2")
    if version not in ("1.2", "1.3"):
        raise ValueError("SELF_HOSTED_TLS_MIN_VERSION must be '1.2' or '1.3'")
    # Validated above; mypy cannot narrow `str` to the Literal.
    return version  # type: ignore[return-value]


def _resolve_conversation_retention_days(source: Mapping[str, str]) -> int:
    """Resolve and validate ``CONVERSATION_RETENTION_DAYS`` (defaults to ``7``).

    0 keeps conversations however old.
    """
    days = _get_int_env(source, "CONVERSATION_RETENTION_DAYS", 7)
    if days not in (0, 7, 30, 90, 365):
        raise ValueError(
            "CONVERSATION_RETENTION_DAYS must be 0 (never), 7, 30, 90 or 365, "
            f"got {days}."
        )
    return days


def _resolve_ocr_image_detail(
    source: Mapping[str, str],
) -> Literal["low", "high", "auto"]:
    """Resolve and validate ``OCR_IMAGE_DETAIL`` (defaults to ``high``).

    Mirrors OpenAI's ``image_url.detail``; the cheaper ``auto`` / ``low`` are
    opt-in.
    """
    detail = _get_str_env(source, "OCR_IMAGE_DETAIL", "high")
    if detail not in ("low", "high", "auto"):
        raise ValueError("OCR_IMAGE_DETAIL must be 'low', 'high', or 'auto'")
    # Validated above; mypy cannot narrow `str` to the Literal.
    return detail  # type: ignore[return-value]


# What the live OpenAI API accepts (checked 2026-11-23 against gpt-6-luna,
# gpt-6.1-terra and gpt-6.2-sol; gpt-6.2-sol alone rejects "none"). "minimal" no
# longer exists and is coerced to "none" below. "max" is listed in the docs but
# rejected by the API, and the compat layer would strip it so the model silently
# runs at its pricier default; only Claude has a "max" tier.
# Verify against the live API before adding a value.
_REASONING_EFFORT_CHOICES: frozenset[str] = frozenset(
    {"none", "low", "medium", "high", "xhigh"}
)


def _resolve_reasoning_effort(
    source: Mapping[str, str],
    var_name: str,
    default: str,
    provider: str,
) -> str:
    """Resolve and validate a reasoning-effort knob, returning a normalised string.

    Each step passes its own *default* (its provider's) and its *provider*,
    which decides whether ``max`` is accepted. A model that rejects the
    parameter has it stripped by the adaptive-compat layer rather than failing
    the call. An unrecognised value raises rather than silently sending the
    wrong effort.
    """
    effort = _get_str_env(source, var_name, default).lower()
    if effort == "minimal":
        # Raising would brick a stored config: validation runs on every boot
        # and every Settings save. "none" is the nearest tier below "low".
        log.warning(
            "config.reasoning_effort_minimal_coerced",
            var_name=var_name,
            coerced_to="none",
        )
        effort = "none"
    allowed = sorted(
        _REASONING_EFFORT_CHOICES | ({"max"} if provider == "anthropic" else set())
    )
    if effort not in allowed:
        hint = (
            " ('max' is valid only when its provider is 'anthropic')"
            if effort == "max"
            else ""
        )
        raise ValueError(f"{var_name} must be one of {allowed}, got {effort!r}{hint}.")
    return effort


def _resolve_chunk_overlap(source: Mapping[str, str], chunk_size: int) -> int:
    """Resolve and validate ``CHUNK_OVERLAP`` against *chunk_size*.

    The overlap must be below the chunk size, or a chunk could never advance
    past its own overlap.
    """
    chunk_overlap = _get_int_env(source, "CHUNK_OVERLAP", 256)
    if not 0 <= chunk_overlap < chunk_size:
        raise ValueError(
            f"CHUNK_OVERLAP must be >= 0 and < CHUNK_SIZE ({chunk_size}), "
            f"got {chunk_overlap}."
        )
    return chunk_overlap


@dataclass(frozen=True, slots=True)
class RelevanceTiers:
    """The three relevance-badge cut-points.

    Named fields rather than a tuple, so a silent swap cannot miscalibrate the
    badges.
    """

    strong: float
    good: float
    partial: float


def _resolve_relevance_tiers(source: Mapping[str, str]) -> RelevanceTiers:
    """Resolve and validate the three relevance-badge cut-points together.

    Defaults 0.70 / 0.66 / 0.60 are calibrated on a
    ``text-embedding-3-large`` 3072-dim index (see the field docstrings for the
    1536-dim caveat). Enforces ``0 <= partial <= good <= strong <= 1``, since
    crossed bands make a tier unreachable; equal cut-points just collapse a band.
    """
    strong = _get_float_env(source, "SEARCH_RELEVANCE_TIER_STRONG", 0.70)
    good = _get_float_env(source, "SEARCH_RELEVANCE_TIER_GOOD", 0.66)
    partial = _get_float_env(source, "SEARCH_RELEVANCE_TIER_PARTIAL", 0.60)

    for key, value in (
        ("SEARCH_RELEVANCE_TIER_STRONG", strong),
        ("SEARCH_RELEVANCE_TIER_GOOD", good),
        ("SEARCH_RELEVANCE_TIER_PARTIAL", partial),
    ):
        if not 0.0 <= value <= 1.0:
            raise ValueError(f"{key} must be between 0.0 and 1.0, got {value}.")

    if not partial <= good <= strong:
        raise ValueError(
            "Relevance tiers must be ordered "
            "SEARCH_RELEVANCE_TIER_PARTIAL <= SEARCH_RELEVANCE_TIER_GOOD <= "
            f"SEARCH_RELEVANCE_TIER_STRONG, got partial={partial}, good={good}, "
            f"strong={strong}."
        )
    return RelevanceTiers(strong=strong, good=good, partial=partial)


def _resolve_server_port(source: Mapping[str, str]) -> int:
    """Resolve and validate ``SEARCH_SERVER_PORT`` to the valid TCP port range."""
    port = _get_int_env(source, "SEARCH_SERVER_PORT", 8080)
    if not 1 <= port <= 65535:
        raise ValueError(f"SEARCH_SERVER_PORT must be between 1 and 65535, got {port}.")
    return port


def _resolve_search_tls_files(
    source: Mapping[str, str],
) -> tuple[str | None, str | None]:
    """Resolve ``SEARCH_TLS_CERT_FILE`` and ``SEARCH_TLS_KEY_FILE`` as a pair.

    Blank means unset. Both or neither must be set: a certificate without its
    key (or the reverse) is a half-done TLS setup that must fail at startup,
    not silently serve plain HTTP. Readability is checked by the search
    server, the only process that opens the files.
    """
    cert = source.get("SEARCH_TLS_CERT_FILE", "").strip() or None
    key = source.get("SEARCH_TLS_KEY_FILE", "").strip() or None
    if (cert is None) != (key is None):
        raise ValueError(
            "SEARCH_TLS_CERT_FILE and SEARCH_TLS_KEY_FILE must be set together "
            "(or both left unset for plain HTTP)."
        )
    return cert, key


_HOST_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def _resolve_cf_access(
    source: Mapping[str, str],
) -> tuple[str | None, tuple[str, ...], tuple[str, ...]]:
    """Resolve the Cloudflare Access settings to ``(issuer, audiences, mcp_audiences)``.

    The team domain is a bare host or an ``https://`` URL; the issuer returned
    is ``https://<host>`` with no trailing slash. Single sign-on is on only when
    the team domain and the site audiences are both set; a half-set group, or
    connector audiences without both, fails at startup. Messages name the
    variables, never their values.
    """
    raw = source.get("SEARCH_CF_ACCESS_TEAM_DOMAIN", "").strip()
    audiences = tuple(_get_csv_env(source, "SEARCH_CF_ACCESS_AUDIENCES", []))
    mcp_audiences = tuple(_get_csv_env(source, "SEARCH_CF_ACCESS_MCP_AUDIENCES", []))

    if raw and not audiences:
        raise ValueError(
            "SEARCH_CF_ACCESS_TEAM_DOMAIN is set but SEARCH_CF_ACCESS_AUDIENCES "
            "is missing."
        )
    if audiences and not raw:
        raise ValueError(
            "SEARCH_CF_ACCESS_AUDIENCES is set but SEARCH_CF_ACCESS_TEAM_DOMAIN "
            "is missing."
        )
    if mcp_audiences and not raw:
        raise ValueError(
            "SEARCH_CF_ACCESS_MCP_AUDIENCES needs SEARCH_CF_ACCESS_TEAM_DOMAIN "
            "and SEARCH_CF_ACCESS_AUDIENCES to be set."
        )
    if not raw:
        return None, (), ()

    host = raw.removeprefix("https://").removesuffix("/").lower()
    if not all(_HOST_LABEL.match(label) for label in host.split(".")):
        raise ValueError(
            "SEARCH_CF_ACCESS_TEAM_DOMAIN must be a bare host name such as "
            "example.cloudflareaccess.com, or an https:// URL of one."
        )
    return f"https://{host}", audiences, mcp_audiences


def _resolve_pricing_refresh_url(source: Mapping[str, str]) -> str:
    """Resolve and validate ``PRICING_REFRESH_URL`` (defaults to ``""`` = disabled).

    Blank disables refresh: the bundled seed is used and no network call is
    made. Otherwise it must be an absolute ``http``/``https`` URL with a host,
    rejected now rather than on the first failed refresh. No trailing-slash
    normalisation: the URL is fetched verbatim, never joined.
    """
    raw = source.get("PRICING_REFRESH_URL", "")
    url = raw.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(
            "PRICING_REFRESH_URL must be an absolute http:// or https:// URL "
            f"(or empty to disable), got {raw!r}."
        )
    return url


# Address ranges plaintext http:// may reach: loopback, RFC 1918, link-local and
# IPv6 unique-local, none of which is routed on the public internet. Narrower
# than ``ipaddress``'s ``is_private`` on purpose: that also covers the
# documentation, benchmarking and reserved ranges (192.0.2.0/24, 198.18.0.0/15,
# 240.0.0.0/4, 2001:db8::/32, ...), which are no deployment's own network, so a
# match there is a typo or a trick rather than a reason to send a token in clear.
# 100.64.0.0/10 (carrier-grade NAT) is left out too: it crosses the ISP's network.
_LOCAL_HTTP_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
)

# Suffixes reserved for, or conventionally used by, names that only resolve
# inside a private network (RFC 6761, RFC 6762, RFC 8375 and ICANN's .internal).
_LOCAL_HTTP_SUFFIXES: tuple[str, ...] = (
    ".local",
    ".internal",
    ".lan",
    ".home.arpa",
    ".localhost",
)

# A host made only of these may be an IPv4 shorthand (2130706433, 0x7f.1,
# 127.1) that the resolver turns into an address without any DNS query.
_NUMERIC_HOST_RE = re.compile(r"[0-9a-fx.]+")


def _is_local_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Whether *address* is in :data:`_LOCAL_HTTP_NETWORKS` (or unspecified)."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    # Connecting to 0.0.0.0 or :: reaches this host; nothing leaves it.
    if address.is_unspecified:
        return True
    return any(address in network for network in _LOCAL_HTTP_NETWORKS)


def _is_local_http_host(host: str) -> bool:
    """Whether plaintext http:// to *host* stays off the public internet.

    True for a loopback, private or link-local IP literal, a single-label name
    (a Docker service such as ``paperless``) and a name under one of
    :data:`_LOCAL_HTTP_SUFFIXES`. Decided from the text alone, never by a DNS
    lookup, so the answer cannot change with the resolver.
    """
    host = host.lower()
    if not host:
        return False
    # An IPv6 zone id (fe80::1%eth0) names an interface, not an address. Strip
    # it from IPv6 literals only: "10.0.0.1%x.example.com" is a DNS name.
    literal = host.split("%", 1)[0] if ":" in host else host
    try:
        return _is_local_address(ipaddress.ip_address(literal))
    except ValueError:
        pass
    if _NUMERIC_HOST_RE.fullmatch(host):
        try:
            packed = socket.inet_aton(host)
        except OSError:
            pass
        else:
            return _is_local_address(ipaddress.IPv4Address(packed))
    # One trailing dot marks a fully-qualified name; it is not another label.
    name = host[:-1] if host.endswith(".") else host
    if not name:
        return False
    if "." not in name:
        return True
    return name.endswith(_LOCAL_HTTP_SUFFIXES)


def _plaintext_http_hosts(url: str) -> list[str] | None:
    """Return the hosts urllib and httpx each read from *url*, or ``None``
    when neither reads it as ``http://``.

    Both parsers are consulted so a URL they disagree on (userinfo or
    backslash tricks) is judged by every host it could reach. A parser that
    rejects the URL contributes an empty host, which is never local.
    """
    views: list[tuple[str, str]] = []
    try:
        parts = urlsplit(url)
        views.append((parts.scheme.lower(), parts.hostname or ""))
    except ValueError:
        views.append((url.partition(":")[0].strip().lower(), ""))
    try:
        parsed = httpx.URL(url)
        views.append(
            (parsed.scheme.lower(), parsed.raw_host.decode("ascii", "replace"))
        )
    except (httpx.InvalidURL, ValueError):
        views.append((url.partition(":")[0].strip().lower(), ""))
    if all(scheme != "http" for scheme, _ in views):
        return None
    return [host for _, host in views]


def _check_http_transport(
    var_name: str, url: str, *, allow_insecure: bool
) -> str | None:
    """Refuse a plaintext ``http://`` *url* to a host that may be public.

    ``https://`` always passes, as does ``http://`` to a host
    :func:`_is_local_http_host` accepts. Anything else raises ``ValueError``
    naming *var_name* and the ``ALLOW_INSECURE_HTTP`` override, unless
    *allow_insecure* is set.

    Returns:
        The non-local host when *allow_insecure* admitted the URL, so the
        caller can warn; otherwise ``None``.
    """
    hosts = _plaintext_http_hosts(url)
    if hosts is None:
        return None
    remote = next((host for host in hosts if not _is_local_http_host(host)), None)
    if remote is None:
        return None
    if allow_insecure:
        return remote
    # Name the host, never the URL: it may carry userinfo credentials.
    target = repr(remote) if remote else "a host that cannot be read"
    raise ValueError(
        f"{var_name} uses plaintext http:// to {target}, which is not a "
        "loopback, private-network or local hostname, so the credentials and "
        "document content sent there would cross the network unencrypted. "
        "Use https://, or set ALLOW_INSECURE_HTTP=true (the 'Allow plaintext "
        "HTTP' toggle in Settings) to accept the risk."
    )
