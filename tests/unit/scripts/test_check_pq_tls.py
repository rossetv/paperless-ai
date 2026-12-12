"""Tests for scripts/check_pq_tls.py, the CI check for post-quantum TLS.

The fixtures are real ClientHellos captured with ``capture_client_hello`` from
Python linked against OpenSSL 3.5 (offers X25519MLKEM768) and OpenSSL 3.0 (does
not). The negatives are crafted with the small TLS encoders below.
"""

from __future__ import annotations

import importlib.util
import ssl
import sys
from pathlib import Path
from types import ModuleType

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _load_script() -> ModuleType:
    # scripts/ is not a package and not on sys.path, so load the file directly.
    path = _REPO_ROOT / "scripts" / "check_pq_tls.py"
    spec = importlib.util.spec_from_file_location("check_pq_tls", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pq = _load_script()

X25519 = 0x001D
SECP256R1 = 0x0017
X25519MLKEM768 = 0x11EC


def _fixture(name: str) -> bytes:
    return bytes.fromhex((_FIXTURES / name).read_text())


OPENSSL_3_5_HELLO = _fixture("client_hello_openssl_3_5.hex")
OPENSSL_3_0_HELLO = _fixture("client_hello_openssl_3_0.hex")


def _u(value: int, size: int) -> bytes:
    return value.to_bytes(size, "big")


def _vec(length_size: int, data: bytes) -> bytes:
    return _u(len(data), length_size) + data


def _ext(ext_type: int, data: bytes) -> bytes:
    return _u(ext_type, 2) + _vec(2, data)


def _groups_ext(*groups: int) -> bytes:
    return _ext(10, _vec(2, b"".join(_u(g, 2) for g in groups)))


def _key_share_ext(*shares: tuple[int, int]) -> bytes:
    entries = b"".join(_u(g, 2) + _vec(2, b"\x42" * n) for g, n in shares)
    return _ext(51, _vec(2, entries))


def _hello_body(*extensions: bytes) -> bytes:
    return (
        _u(0x0303, 2)
        + b"\x00" * 32
        + _vec(1, b"\x11" * 32)
        + _vec(2, _u(0x1301, 2))
        + _vec(1, b"\x00")
        + _vec(2, b"".join(extensions))
    )


def _records(
    body: bytes, *, fragment: int = 2**14, content_type: int = 22, msg_type: int = 1
) -> bytes:
    message = _u(msg_type, 1) + _vec(3, body)
    out = b""
    for start in range(0, len(message), fragment):
        chunk = message[start : start + fragment]
        out += _u(content_type, 1) + _u(0x0301, 2) + _vec(2, chunk)
    return out


PQ_OFFER = (
    _groups_ext(X25519MLKEM768, X25519),
    _key_share_ext((X25519MLKEM768, 1216), (X25519, 32)),
)


# --- Real captured ClientHellos ------------------------------------------------


def test_openssl_3_5_hello_offers_the_hybrid_group() -> None:
    summary = pq.summarise_client_hello(OPENSSL_3_5_HELLO)

    assert summary.supported_groups[0] == X25519MLKEM768
    assert X25519 in summary.supported_groups
    assert dict(summary.key_shares) == {X25519MLKEM768: 1216, X25519: 32}
    assert pq.find_problems(summary) == []


def test_openssl_3_0_hello_lacks_the_hybrid_group() -> None:
    summary = pq.summarise_client_hello(OPENSSL_3_0_HELLO)

    assert X25519MLKEM768 not in summary.supported_groups
    assert dict(summary.key_shares) == {X25519: 32}
    problems = pq.find_problems(summary)
    assert len(problems) == 2
    assert "supported_groups does not list X25519MLKEM768" in problems[0]
    assert "key_share has no entry for X25519MLKEM768" in problems[1]


@pytest.mark.parametrize("cut", [0, 1, 4, 5, 6, 200, len(OPENSSL_3_5_HELLO) - 1])
def test_truncated_real_hello_is_incomplete(cut: int) -> None:
    with pytest.raises(pq.IncompleteClientHelloError):
        pq.summarise_client_hello(OPENSSL_3_5_HELLO[:cut])


# --- Crafted ClientHellos ------------------------------------------------------


def test_crafted_pq_offer_passes() -> None:
    summary = pq.summarise_client_hello(_records(_hello_body(*PQ_OFFER)))

    assert summary.supported_groups == (X25519MLKEM768, X25519)
    assert summary.key_shares == ((X25519MLKEM768, 1216), (X25519, 32))
    assert pq.find_problems(summary) == []


def test_hello_fragmented_across_records_is_reassembled() -> None:
    whole = pq.summarise_client_hello(_records(_hello_body(*PQ_OFFER)))
    split = pq.summarise_client_hello(_records(_hello_body(*PQ_OFFER), fragment=100))

    assert split == whole


def test_missing_group_in_supported_groups_fails() -> None:
    body = _hello_body(
        _groups_ext(X25519, SECP256R1),
        _key_share_ext((X25519MLKEM768, 1216), (X25519, 32)),
    )

    problems = pq.find_problems(pq.summarise_client_hello(_records(body)))

    assert problems == ["supported_groups does not list X25519MLKEM768 (0x11ec)"]


def test_group_listed_without_key_share_fails() -> None:
    body = _hello_body(
        _groups_ext(X25519MLKEM768, X25519), _key_share_ext((X25519, 32))
    )

    problems = pq.find_problems(pq.summarise_client_hello(_records(body)))

    assert problems == ["key_share has no entry for X25519MLKEM768 (0x11ec)"]


def test_hybrid_key_share_of_wrong_length_fails() -> None:
    body = _hello_body(
        _groups_ext(X25519MLKEM768), _key_share_ext((X25519MLKEM768, 1184))
    )

    problems = pq.find_problems(pq.summarise_client_hello(_records(body)))

    assert problems == [
        "the X25519MLKEM768 (0x11ec) key share is 1184 bytes, expected 1216"
    ]


def test_missing_extensions_are_reported() -> None:
    summary = pq.summarise_client_hello(_records(_hello_body()))

    assert summary.supported_groups is None
    assert summary.key_shares is None
    assert pq.find_problems(summary) == [
        "the ClientHello has no supported_groups extension",
        "the ClientHello has no key_share extension",
    ]


def test_group_codepoint_inside_another_extension_is_not_counted() -> None:
    """0x11EC bytes elsewhere in the hello must not satisfy the check."""
    decoy = _ext(0xFF01, _u(X25519MLKEM768, 2) * 4)
    body = _hello_body(decoy, _groups_ext(X25519), _key_share_ext((X25519, 32)))

    problems = pq.find_problems(pq.summarise_client_hello(_records(body)))

    assert len(problems) == 2


# --- Malformed input -----------------------------------------------------------


def test_truncated_record_body_is_incomplete() -> None:
    data = _records(_hello_body(*PQ_OFFER))

    with pytest.raises(pq.IncompleteClientHelloError, match="record body"):
        pq.extract_client_hello(data[:-10])


def test_message_spanning_a_missing_record_is_incomplete() -> None:
    data = _records(_hello_body(*PQ_OFFER), fragment=100)

    with pytest.raises(pq.IncompleteClientHelloError, match="record header"):
        pq.extract_client_hello(data[:105])


def test_extension_overrunning_the_hello_is_malformed_not_incomplete() -> None:
    bad_ext = _u(10, 2) + _u(500, 2) + b"\x00\x02\x00\x1d"
    body = _hello_body(bad_ext)

    with pytest.raises(pq.ClientHelloError) as excinfo:
        pq.summarise_client_hello(_records(body))
    assert not isinstance(excinfo.value, pq.IncompleteClientHelloError)


def test_non_handshake_record_is_rejected() -> None:
    data = _records(_hello_body(*PQ_OFFER), content_type=21)

    with pytest.raises(pq.ClientHelloError, match="content type 21"):
        pq.extract_client_hello(data)


def test_non_client_hello_message_is_rejected() -> None:
    data = _records(_hello_body(*PQ_OFFER), msg_type=2)

    with pytest.raises(pq.ClientHelloError, match="message type 2"):
        pq.extract_client_hello(data)


@pytest.mark.parametrize("length", [0, 2**14 + 1])
def test_record_length_out_of_range_is_rejected(length: int) -> None:
    data = _u(22, 1) + _u(0x0301, 2) + _u(length, 2) + b"\x00" * length

    with pytest.raises(pq.ClientHelloError, match="out of range"):
        pq.extract_client_hello(data)


def test_trailing_data_after_the_hello_is_rejected() -> None:
    data = _records(_hello_body(*PQ_OFFER)) + _records(b"\x00")

    with pytest.raises(pq.ClientHelloError, match="unexpected data"):
        pq.extract_client_hello(data)


def test_duplicate_extension_is_rejected() -> None:
    body = _hello_body(*PQ_OFFER, _groups_ext(X25519))

    with pytest.raises(pq.ClientHelloError, match="appears twice"):
        pq.summarise_client_hello(_records(body))


def test_duplicate_key_share_group_is_rejected() -> None:
    body = _hello_body(_key_share_ext((X25519, 32), (X25519, 32)))

    with pytest.raises(pq.ClientHelloError, match="two key shares"):
        pq.summarise_client_hello(_records(body))


def test_odd_length_group_list_is_rejected() -> None:
    body = _hello_body(_ext(10, _vec(2, b"\x11\xec\x00")))

    with pytest.raises(pq.ClientHelloError, match="invalid length"):
        pq.summarise_client_hello(_records(body))


def test_wrong_legacy_version_is_rejected() -> None:
    body = _u(0x0301, 2) + _hello_body(*PQ_OFFER)[2:]

    with pytest.raises(pq.ClientHelloError, match="legacy_version"):
        pq.summarise_client_hello(_records(body))


# --- Live capture and main() ---------------------------------------------------


def test_capture_returns_a_parseable_hello_on_any_openssl() -> None:
    raw = pq.capture_client_hello(ssl.create_default_context())

    summary = pq.summarise_client_hello(raw)

    assert summary.supported_groups
    assert summary.key_shares


@pytest.mark.skipif(
    ssl.OPENSSL_VERSION_INFO[:2] < (3, 5), reason="needs OpenSSL 3.5 or later"
)
def test_main_passes_on_this_interpreter(capsys: pytest.CaptureFixture[str]) -> None:
    assert pq.main() == 0
    assert "OK: the default TLS client offers X25519MLKEM768" in capsys.readouterr().out


def test_main_passes_with_a_pq_hello(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(pq.ssl, "OPENSSL_VERSION_INFO", (3, 5, 0, 0, 0))
    monkeypatch.setattr(pq, "capture_client_hello", lambda _ctx: OPENSSL_3_5_HELLO)

    assert pq.main() == 0

    out = capsys.readouterr().out
    assert "supported_groups: X25519MLKEM768 (0x11ec), x25519 (0x001d)" in out
    assert "key_share: X25519MLKEM768 (0x11ec) [1216 bytes]" in out


def test_main_fails_without_the_hybrid_group(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(pq.ssl, "OPENSSL_VERSION_INFO", (3, 5, 0, 0, 0))
    monkeypatch.setattr(pq, "capture_client_hello", lambda _ctx: OPENSSL_3_0_HELLO)

    assert pq.main() == 1

    err = capsys.readouterr().err
    assert "FAIL: supported_groups does not list X25519MLKEM768" in err
    assert "FAIL: key_share has no entry for X25519MLKEM768" in err


def test_main_fails_on_old_openssl(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(pq.ssl, "OPENSSL_VERSION_INFO", (3, 4, 0, 0, 0))
    monkeypatch.setattr(pq, "capture_client_hello", lambda _ctx: OPENSSL_3_5_HELLO)

    assert pq.main() == 1
    assert "FAIL: OpenSSL 3.5 or later is required" in capsys.readouterr().err


def test_main_fails_when_capture_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _refuse(_ctx: ssl.SSLContext) -> bytes:
        raise ConnectionResetError("reset")

    monkeypatch.setattr(pq.ssl, "OPENSSL_VERSION_INFO", (3, 5, 0, 0, 0))
    monkeypatch.setattr(pq, "capture_client_hello", _refuse)

    assert pq.main() == 1
    assert "FAIL: could not capture the ClientHello: reset" in capsys.readouterr().err
