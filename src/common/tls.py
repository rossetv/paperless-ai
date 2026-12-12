"""Outbound TLS policy: the ``ssl.SSLContext`` every outbound HTTPS client uses.

Two policies, built here so no client falls back to httpx's TLS 1.2 default:

* **OpenAI** — TLS 1.3 minimum. OpenAI's API serves TLS 1.3, so the floor costs
  nothing and rules out a downgrade to 1.2.
* **Self-hosted** (Paperless, Ollama, the operator's ``PRICING_REFRESH_URL``) —
  the floor is ``SELF_HOSTED_TLS_MIN_VERSION`` (default ``1.2``), because a
  home-lab reverse proxy may not offer 1.3 yet.

CA trust is exactly httpx's own default, via :func:`httpx.create_ssl_context`:
with ``trust_env`` it honours ``SSL_CERT_FILE`` then ``SSL_CERT_DIR``, otherwise
it uses certifi. Each caller passes the ``trust_env`` of the client the context
is for, because httpx ignores the environment for a context it is handed.

Key-exchange groups are deliberately left to OpenSSL: 3.5 and later already
offer the hybrid ``X25519MLKEM768`` first, and Python 3.11 cannot set groups.
"""

from __future__ import annotations

import ssl

import httpx
import structlog

log = structlog.get_logger(__name__)

# The values SELF_HOSTED_TLS_MIN_VERSION accepts, mapped to the protocol floor.
SELF_HOSTED_TLS_MIN_VERSIONS: dict[str, ssl.TLSVersion] = {
    "1.2": ssl.TLSVersion.TLSv1_2,
    "1.3": ssl.TLSVersion.TLSv1_3,
}

# The first OpenSSL release whose default groups include a hybrid post-quantum
# key exchange (X25519MLKEM768).
_HYBRID_PQ_MIN_OPENSSL = (3, 5)


def _build_context(
    minimum_version: ssl.TLSVersion, *, trust_env: bool
) -> ssl.SSLContext:
    """Build httpx's default verifying context and raise its protocol floor."""
    context = httpx.create_ssl_context(trust_env=trust_env)
    context.minimum_version = minimum_version
    return context


def openai_ssl_context(*, trust_env: bool) -> ssl.SSLContext:
    """Return a verifying context for the OpenAI API: TLS 1.3 minimum.

    *trust_env* must match the ``trust_env`` of the httpx client it is passed to.
    """
    return _build_context(ssl.TLSVersion.TLSv1_3, trust_env=trust_env)


def self_hosted_ssl_context(min_version: str, *, trust_env: bool) -> ssl.SSLContext:
    """Return a verifying context for a self-hosted endpoint.

    *min_version* is the ``SELF_HOSTED_TLS_MIN_VERSION`` value (``"1.2"`` or
    ``"1.3"``); *trust_env* must match the ``trust_env`` of the httpx client it
    is passed to. A plain ``http://`` URL never uses the context.

    Raises:
        ValueError: *min_version* is not a supported value.
    """
    try:
        minimum_version = SELF_HOSTED_TLS_MIN_VERSIONS[min_version]
    except KeyError:
        raise ValueError(
            f"Unsupported self-hosted TLS minimum version {min_version!r}"
        ) from None
    return _build_context(minimum_version, trust_env=trust_env)


def log_openssl_version() -> None:
    """Log the linked OpenSSL version; warn when it lacks hybrid PQ key exchange.

    Called once at process start. Anything other than OpenSSL 3.5 or later
    (including LibreSSL) gets the warning, since only that is known to offer
    ``X25519MLKEM768`` by default.
    """
    version = ssl.OPENSSL_VERSION
    log.info("Linked TLS library", openssl_version=version)
    is_openssl = version.startswith("OpenSSL ")
    if not is_openssl or ssl.OPENSSL_VERSION_INFO[:2] < _HYBRID_PQ_MIN_OPENSSL:
        log.warning(
            "TLS library is not OpenSSL 3.5 or later; outbound TLS cannot "
            "negotiate hybrid post-quantum key exchange (X25519MLKEM768)",
            openssl_version=version,
        )
