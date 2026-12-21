"""Tests for search.cf_access: nothing forged, unsigned or foreign passes."""

from __future__ import annotations

import json
import threading

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from search.cf_access import AccessTokenError, AccessVerifier

ISSUER = "https://team.example.com"
AUD = "app-aud-1"


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


KEY = _key()
OTHER = _key()


def _jwk(key, kid):
    d = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    d.update(kid=kid, alg="RS256", use="sig")
    return d


def _token(key=KEY, kid="k1", alg="RS256", **over):
    claims = {
        "iss": ISSUER,
        "aud": [AUD],
        "exp": 4_000_000_000,
        "email": " Alice@Example.com ",
    }
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


class Net:
    """A fake certs endpoint that counts hits."""

    def __init__(self, keys=None, status=200, body=None):
        self.keys = keys if keys is not None else [_jwk(KEY, "k1")]
        self.status = status
        self.body = body
        self.hits = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.hits += 1
        assert str(request.url) == ISSUER + "/cdn-cgi/access/certs"
        if self.body is not None:
            return httpx.Response(self.status, content=self.body)
        return httpx.Response(self.status, json={"keys": self.keys})


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _verifier(net=None, clock=None):
    net = net or Net()
    return AccessVerifier(
        ISSUER, transport=httpx.MockTransport(net), clock=clock or Clock()
    ), net


def test_valid_token_returns_trimmed_lowercase_email() -> None:
    v, _ = _verifier()
    assert v.verify(_token(), [AUD]) == "alice@example.com"


def test_audience_may_be_any_of_the_accepted_ones() -> None:
    v, _ = _verifier()
    assert v.verify(_token(), ["other", AUD]) == "alice@example.com"


@pytest.mark.parametrize(
    "token_kw",
    [
        {"exp": 1},
        {"aud": ["someone-else"]},
        {"iss": "https://evil.example.com"},
        {"email": None},
        {"email": ""},
        {"email": "   "},
        {"exp": None},
        {"key": OTHER},
    ],
)
def test_bad_claims_or_signature_are_refused(token_kw) -> None:
    v, _ = _verifier()
    with pytest.raises(AccessTokenError):
        v.verify(_token(**token_kw), [AUD])


def test_no_accepted_audience_refuses_everything() -> None:
    v, _ = _verifier()
    with pytest.raises(AccessTokenError):
        v.verify(_token(), [])


def test_alg_none_is_refused() -> None:
    v, _ = _verifier()
    tok = jwt.encode(
        {"iss": ISSUER, "aud": [AUD], "exp": 4_000_000_000, "email": "a@b.co"},
        None,
        algorithm="none",
        headers={"kid": "k1"},
    )
    with pytest.raises(AccessTokenError):
        v.verify(tok, [AUD])


def test_hs256_signed_with_the_public_key_is_refused() -> None:
    v, _ = _verifier()
    pem = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    import hashlib
    import hmac
    import base64

    def b64(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=")

    head = b64(json.dumps({"alg": "HS256", "kid": "k1", "typ": "JWT"}).encode())
    body = b64(
        json.dumps(
            {"iss": ISSUER, "aud": [AUD], "exp": 4_000_000_000, "email": "a@b.co"}
        ).encode()
    )
    sig = b64(hmac.new(pem, head + b"." + body, hashlib.sha256).digest())
    with pytest.raises(AccessTokenError):
        v.verify((head + b"." + body + b"." + sig).decode(), [AUD])


def test_garbage_token_is_refused_without_echoing_it() -> None:
    v, _ = _verifier()
    with pytest.raises(AccessTokenError) as ei:
        v.verify("not-a-jwt-secret-value", [AUD])
    assert "secret-value" not in str(ei.value)


def test_keys_are_cached_between_calls() -> None:
    v, net = _verifier()
    v.verify(_token(), [AUD])
    v.verify(_token(), [AUD])
    assert net.hits == 1


def test_keys_are_refetched_after_an_hour() -> None:
    clock = Clock()
    v, net = _verifier(clock=clock)
    v.verify(_token(), [AUD])
    clock.t += 3601
    v.verify(_token(), [AUD])
    assert net.hits == 2


def test_unknown_kid_refetches_once_then_is_rate_limited() -> None:
    clock = Clock()
    v, net = _verifier(clock=clock)
    v.verify(_token(), [AUD])
    clock.t += 11
    for _ in range(3):
        with pytest.raises(AccessTokenError):
            v.verify(_token(kid="rotated"), [AUD])
    assert net.hits == 2  # the first fetch plus one refetch
    clock.t += 11
    net.keys = [_jwk(KEY, "k1"), _jwk(OTHER, "rotated")]
    assert v.verify(_token(OTHER, kid="rotated"), [AUD]) == "alice@example.com"
    assert net.hits == 3


def test_fetch_failure_refuses_and_does_not_leak_the_token() -> None:
    v, _ = _verifier(Net(status=500))
    tok = _token()
    with pytest.raises(AccessTokenError) as ei:
        v.verify(tok, [AUD])
    assert tok not in str(ei.value)


def test_oversized_key_response_is_refused() -> None:
    padded = json.dumps({"keys": [_jwk(KEY, "k1")], "pad": "x" * 1_000_001}).encode()
    v, _ = _verifier(Net(body=padded))
    with pytest.raises(AccessTokenError):
        v.verify(_token(), [AUD])


def test_redirect_from_the_certs_url_is_not_followed() -> None:
    def handler(request):
        if request.url.host == "team.example.com":
            return httpx.Response(
                302, headers={"location": "https://evil.example.com/keys"}
            )
        raise AssertionError("redirect was followed")

    v = AccessVerifier(ISSUER, transport=httpx.MockTransport(handler), clock=Clock())
    with pytest.raises(AccessTokenError):
        v.verify(_token(), [AUD])


def test_non_rsa_keys_in_the_set_are_ignored() -> None:
    # A malformed EC entry would make from_jwk raise if it were not filtered out.
    ec = {"kty": "EC", "kid": "k2", "crv": "P-256", "x": "AA", "y": "AA"}
    v, _ = _verifier(Net(keys=[ec, _jwk(KEY, "k1")]))
    assert v.verify(_token(), [AUD]) == "alice@example.com"


def test_non_rsa_key_does_not_shadow_the_rsa_key_of_the_same_kid() -> None:
    ec = {"kty": "EC", "kid": "k1", "crv": "P-256", "x": "AA", "y": "AA"}
    v, _ = _verifier(Net(keys=[_jwk(KEY, "k1"), ec]))
    assert v.verify(_token(), [AUD]) == "alice@example.com"


def test_kelvin_sign_is_not_folded_into_ascii_k() -> None:
    v, _ = _verifier()
    got = v.verify(_token(email="\u212aaren@Example.com"), [AUD])
    assert got != "karen@example.com"
    assert got == "\u212aaren@example.com"


def test_cached_key_verifies_while_a_fetch_is_in_progress() -> None:
    clock = Clock()
    gate = threading.Event()
    entered = threading.Event()
    net = Net()

    def handler(request):
        if net.hits >= 1:
            entered.set()
            assert gate.wait(10)
        return net(request)

    v = AccessVerifier(ISSUER, transport=httpx.MockTransport(handler), clock=clock)
    assert v.verify(_token(), [AUD]) == "alice@example.com"
    clock.t += 11
    slow_outcome: list[str] = []

    def slow_call() -> None:
        try:
            v.verify(_token(kid="rotated"), [AUD])
            slow_outcome.append("accepted")
        except AccessTokenError:
            slow_outcome.append("refused")

    slow = threading.Thread(target=slow_call)
    slow.start()
    try:
        assert entered.wait(10)
        done: list[str] = []
        fast = threading.Thread(target=lambda: done.append(v.verify(_token(), [AUD])))
        fast.start()
        fast.join(5)
    finally:
        gate.set()
        slow.join(10)
    assert done == ["alice@example.com"]
    assert slow_outcome == ["refused"]


HOUR = 3600
DAY = 24 * HOUR


def _failing_after_first(clock_net=None):
    clock = Clock()
    net = Net()
    state = {"down": False}

    def handler(request):
        if state["down"]:
            raise httpx.ConnectError("proxy blip")
        return net(request)

    v = AccessVerifier(ISSUER, transport=httpx.MockTransport(handler), clock=clock)
    return v, clock, net, state


def test_known_kid_is_accepted_for_a_day_while_refresh_keeps_failing() -> None:
    v, clock, _, state = _failing_after_first()
    v.verify(_token(), [AUD])
    state["down"] = True
    clock.t += 2 * HOUR
    assert v.verify(_token(), [AUD]) == "alice@example.com"
    clock.t += 20 * HOUR
    assert v.verify(_token(), [AUD]) == "alice@example.com"


def test_unknown_kid_is_refused_while_refresh_fails_within_grace() -> None:
    v, clock, _, state = _failing_after_first()
    v.verify(_token(), [AUD])
    state["down"] = True
    clock.t += 2 * HOUR
    with pytest.raises(AccessTokenError):
        v.verify(_token(kid="rotated"), [AUD])


def test_known_kid_is_refused_a_day_after_the_last_good_fetch() -> None:
    v, clock, _, state = _failing_after_first()
    v.verify(_token(), [AUD])
    state["down"] = True
    clock.t += DAY + 1
    with pytest.raises(AccessTokenError):
        v.verify(_token(), [AUD])


def test_refresh_is_retried_after_failures_and_recovers() -> None:
    v, clock, net, state = _failing_after_first()
    v.verify(_token(), [AUD])
    state["down"] = True
    clock.t += 2 * HOUR
    v.verify(_token(), [AUD])  # refresh fails, grace key used
    state["down"] = False
    net.keys = [_jwk(KEY, "k1"), _jwk(OTHER, "rotated")]
    clock.t += 11
    assert v.verify(_token(OTHER, kid="rotated"), [AUD]) == "alice@example.com"
    assert net.hits == 2


def test_failed_refresh_is_not_retried_within_the_rate_limit() -> None:
    v, clock, net, state = _failing_after_first()
    v.verify(_token(), [AUD])
    state["down"] = True
    clock.t += 2 * HOUR
    v.verify(_token(), [AUD])
    state["down"] = False
    clock.t += 5
    v.verify(_token(), [AUD])  # still on grace keys, no fetch yet
    assert net.hits == 1


def test_requests_during_a_refresh_use_the_grace_keys_instead_of_waiting() -> None:
    clock = Clock()
    gate = threading.Event()
    entered = threading.Event()
    net = Net()

    def handler(request):
        if net.hits >= 1:
            entered.set()
            assert gate.wait(10)
        return net(request)

    v = AccessVerifier(ISSUER, transport=httpx.MockTransport(handler), clock=clock)
    v.verify(_token(), [AUD])
    clock.t += 2 * HOUR
    refresher = threading.Thread(target=lambda: v.verify(_token(), [AUD]))
    refresher.start()
    done: list[str] = []
    try:
        assert entered.wait(10)
        other = threading.Thread(target=lambda: done.append(v.verify(_token(), [AUD])))
        other.start()
        other.join(2)
        # Checked while the refresh is still held open: waiting on it would fail this.
        assert not other.is_alive()
        assert done == ["alice@example.com"]
    finally:
        gate.set()
        refresher.join(10)


def test_two_threads_after_expiry_both_succeed_on_one_fetch() -> None:
    # Past the grace window there are no usable old keys, so the second thread
    # can only succeed by finding the keys the first one just fetched.
    clock = Clock()
    gate = threading.Event()
    entered = threading.Event()
    net = Net()

    def handler(request):
        if net.hits >= 1:
            entered.set()
            assert gate.wait(10)
        return net(request)

    v = AccessVerifier(ISSUER, transport=httpx.MockTransport(handler), clock=clock)
    v.verify(_token(), [AUD])
    clock.t += DAY + 1
    results: list[str] = []

    def call() -> None:
        try:
            results.append(v.verify(_token(), [AUD]))
        except AccessTokenError:
            results.append("refused")

    first = threading.Thread(target=call)
    first.start()
    assert entered.wait(10)
    second = threading.Thread(target=call)
    second.start()
    second.join(0.2)  # let it queue behind the fetch lock
    gate.set()
    first.join(10)
    second.join(10)
    assert results == ["alice@example.com"] * 2
    assert net.hits == 2


def test_key_fetch_honours_proxy_environment_variables(monkeypatch) -> None:
    seen: list[bool] = []
    real = httpx.Client

    def spy(*args, **kwargs):
        seen.append(kwargs.get("trust_env"))
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", spy)
    v, _ = _verifier()
    v.verify(_token(), [AUD])
    assert seen == [True]
