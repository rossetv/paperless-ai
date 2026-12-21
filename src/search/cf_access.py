"""Verify the signed token Cloudflare Access forwards, and name who it is for.

Access puts a JWT in the ``Cf-Access-Jwt-Assertion`` header. :meth:`AccessVerifier.verify`
accepts it only when it is RS256, signed by a key in the team's published key
set, issued by that team, meant for one of the accepted applications, unexpired
and carrying an email. Every other outcome is an :class:`AccessTokenError`;
nothing here ever lets a token through on a failure.

The check is synchronous and may fetch keys over the network, so async callers
run it in a worker thread.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Collection
from typing import Any

import httpx
import jwt
import structlog
from jwt.algorithms import RSAAlgorithm

log = structlog.get_logger(__name__)

KEY_TTL_SECONDS = 3600.0
KEY_GRACE_SECONDS = 24 * 3600.0
REFETCH_MIN_INTERVAL_SECONDS = 10.0
LEEWAY_SECONDS = 30
FETCH_TIMEOUT_SECONDS = 10.0
MAX_JWKS_BYTES = 1_000_000
# str.lower() also folds non-ASCII letters (the Kelvin sign becomes "k"), which would
# merge two different emails; SQLite's lower() is ASCII-only, so match it.
_ASCII_LOWER = {c: c + 32 for c in range(ord("A"), ord("Z") + 1)}


class AccessTokenError(Exception):
    """The token is not acceptable. The message never contains the token."""


class AccessVerifier:
    """Checks Access tokens of one team, caching the team's signing keys.

    Args:
        issuer: ``https://<team host>``, the exact ``iss`` the tokens carry;
            the keys are fetched from ``<issuer>/cdn-cgi/access/certs``.
        transport: Replaces the network, for tests.
        clock: Monotonic seconds, for tests.
    """

    def __init__(
        self,
        issuer: str,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._issuer = issuer
        self._certs_url = issuer.rstrip("/") + "/cdn-cgi/access/certs"
        self._transport = transport
        self._clock = clock
        # Only one fetch runs at a time; lookups of cached keys never take this lock.
        self._fetch_lock = threading.Lock()
        # (fetched_at, keys), replaced whole so a reader never sees a half-update.
        self._cache: tuple[float, dict[str, Any]] | None = None
        self._last_attempt: float | None = None

    def verify(self, token: str, audiences: Collection[str]) -> str:
        """Return the token's email, trimmed and ASCII lower-cased.

        Raises:
            AccessTokenError: for any token that is not fully valid, and when
                the signing keys cannot be had.
        """
        if not audiences:
            raise AccessTokenError("no accepted audience is configured")
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256":
                raise AccessTokenError("token is not RS256")
            kid = header.get("kid")
            if not isinstance(kid, str) or not kid:
                raise AccessTokenError("token has no key id")
            key = self._key_for(kid)
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=list(audiences),
                issuer=self._issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iss", "aud"]},
            )
        except AccessTokenError:
            raise
        except jwt.PyJWTError as exc:
            raise AccessTokenError(f"token rejected: {type(exc).__name__}") from None
        email = claims.get("email")
        if not isinstance(email, str) or not email.strip():
            raise AccessTokenError("token has no email")
        return email.strip().translate(_ASCII_LOWER)

    def _cached(self, kid: str, max_age: float) -> Any:
        cache = self._cache
        if cache is not None and self._clock() - cache[0] < max_age:
            return cache[1].get(kid)
        return None

    def _key_for(self, kid: str) -> Any:
        key = self._cached(kid, KEY_TTL_SECONDS)
        if key is not None:
            return key
        # Past the TTL the last good set still vouches for its own kids for a while,
        # so a failed or in-flight refresh does not lock everyone out.
        stale = self._cached(kid, KEY_GRACE_SECONDS)
        if stale is not None:
            if not self._fetch_lock.acquire(blocking=False):
                return stale  # another thread is refreshing
        else:
            self._fetch_lock.acquire()
        try:
            # Another thread may have just fetched.
            key = self._cached(kid, KEY_TTL_SECONDS)
            if key is not None:
                return key
            now = self._clock()
            if (
                self._last_attempt is not None
                and now - self._last_attempt < REFETCH_MIN_INTERVAL_SECONDS
            ):
                keys = None
            else:
                self._last_attempt = now
                try:
                    keys = self._fetch_keys()
                except AccessTokenError:
                    if stale is None:
                        raise
                    return stale
                self._cache = (now, keys)
        finally:
            self._fetch_lock.release()
        if keys is None:
            if stale is not None:
                return stale
            raise AccessTokenError("signing key unknown")
        key = keys.get(kid)
        if key is None:
            raise AccessTokenError("signing key unknown")
        return key

    def _fetch_keys(self) -> dict[str, Any]:
        try:
            with (
                httpx.Client(
                    timeout=FETCH_TIMEOUT_SECONDS,
                    follow_redirects=False,
                    # The server reaches Cloudflare only through the outbound proxy.
                    trust_env=True,
                    transport=self._transport,
                ) as client,
                client.stream("GET", self._certs_url) as resp,
            ):
                resp.raise_for_status()
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > MAX_JWKS_BYTES:
                        raise AccessTokenError("signing key response too large")
            doc = json.loads(body)
            entries = doc["keys"]
            keys: dict[str, Any] = {}
            for entry in entries:
                if entry.get("kty") == "RSA" and isinstance(entry.get("kid"), str):
                    keys[entry["kid"]] = RSAAlgorithm.from_jwk(entry)
        except AccessTokenError:
            log.warning("cf_access_keys_unavailable", reason="too_large")
            raise
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            jwt.PyJWTError,
        ) as exc:
            log.warning("cf_access_keys_unavailable", error=type(exc).__name__)
            raise AccessTokenError("signing keys unavailable") from None
        return keys
