"""Check that this Python's default TLS client offers post-quantum key exchange.

OpenSSL 3.5 and later put the hybrid group X25519MLKEM768 (IANA codepoint
0x11EC) first in the default TLS 1.3 ClientHello: it is listed in
``supported_groups`` and a key share for it is sent up front. The runtime image
inherits whatever OpenSSL its base image links, so CI runs this script inside the
built image to catch a base-image change that silently drops the hybrid group.

The script opens a loopback listener, starts a handshake to it with
:func:`ssl.create_default_context` (which httpx, the app's outbound HTTP client,
builds its TLS context on), captures the raw ClientHello and parses the TLS
record, handshake and extension layers to find the offered groups and key shares.
Nothing leaves the host.

Standard library only, so it runs in the runtime image as-is::

    docker run --rm --entrypoint python -v "$PWD/scripts:/checks:ro" IMAGE \\
        /checks/check_pq_tls.py

Exits 0 when the hybrid group is offered, 1 otherwise.
"""

from __future__ import annotations

import socket
import ssl
import sys
from dataclasses import dataclass

MIN_OPENSSL = (3, 5)

X25519MLKEM768 = 0x11EC
# ML-KEM-768 encapsulation key (1184 bytes) followed by an X25519 public key
# (32 bytes): draft-ietf-tls-ecdhe-mlkem, section 4.
X25519MLKEM768_KEY_SHARE_LEN = 1184 + 32

GROUP_NAMES = {
    0x0017: "secp256r1",
    0x0018: "secp384r1",
    0x0019: "secp521r1",
    0x001D: "x25519",
    0x001E: "x448",
    0x0100: "ffdhe2048",
    0x0101: "ffdhe3072",
    0x0102: "ffdhe4096",
    0x0103: "ffdhe6144",
    0x0104: "ffdhe8192",
    0x0200: "MLKEM512",
    0x0201: "MLKEM768",
    0x0202: "MLKEM1024",
    0x11EB: "SecP256r1MLKEM768",
    0x11EC: "X25519MLKEM768",
    0x11ED: "SecP384r1MLKEM1024",
}

_CONTENT_TYPE_HANDSHAKE = 22
_HANDSHAKE_CLIENT_HELLO = 1
_RECORD_HEADER_LEN = 5
_MAX_RECORD_LEN = 2**14
_EXT_SUPPORTED_GROUPS = 10
_EXT_KEY_SHARE = 51


class ClientHelloError(ValueError):
    """The bytes are not a well-formed TLS ClientHello."""


class IncompleteClientHelloError(ClientHelloError):
    """The bytes end before the ClientHello does; more may still arrive."""


@dataclass(frozen=True)
class ClientHelloSummary:
    """The key-exchange offer of a ClientHello.

    ``supported_groups`` lists the offered groups in preference order;
    ``key_shares`` pairs each key share's group with its key length. Either is
    ``None`` when the ClientHello lacks that extension.
    """

    supported_groups: tuple[int, ...] | None
    key_shares: tuple[tuple[int, int], ...] | None


class _Reader:
    """Bounds-checked big-endian reader over one TLS structure."""

    def __init__(self, data: bytes, what: str) -> None:
        self._data = data
        self._pos = 0
        self._what = what

    def remaining(self) -> int:
        return len(self._data) - self._pos

    def take(self, n: int, field: str) -> bytes:
        if self.remaining() < n:
            raise ClientHelloError(
                f"{self._what}: {field} needs {n} bytes, only {self.remaining()} left"
            )
        chunk = self._data[self._pos : self._pos + n]
        self._pos += n
        return chunk

    def uint(self, size: int, field: str) -> int:
        return int.from_bytes(self.take(size, field), "big")

    def vector(self, length_size: int, field: str) -> bytes:
        return self.take(self.uint(length_size, f"{field} length"), field)

    def expect_end(self) -> None:
        if self.remaining():
            raise ClientHelloError(
                f"{self._what}: {self.remaining()} unexpected trailing bytes"
            )


def group_name(group: int) -> str:
    """Return ``name (0xNNNN)`` for a named group codepoint."""
    return f"{GROUP_NAMES.get(group, 'unknown')} (0x{group:04x})"


def extract_client_hello(data: bytes) -> bytes:
    """Reassemble the ClientHello handshake body from raw TLS records.

    Raises :class:`IncompleteClientHelloError` when *data* stops before the
    message is complete, and :class:`ClientHelloError` when it is malformed.
    """
    handshake = bytearray()
    pos = 0
    while True:
        if handshake and handshake[0] != _HANDSHAKE_CLIENT_HELLO:
            raise ClientHelloError(
                f"handshake message type {handshake[0]}, expected ClientHello (1)"
            )
        if len(handshake) >= 4:
            msg_len = int.from_bytes(handshake[1:4], "big")
            if len(handshake) >= 4 + msg_len:
                break
        if len(data) - pos < _RECORD_HEADER_LEN:
            raise IncompleteClientHelloError("TLS record header truncated")
        content_type = data[pos]
        record_version = int.from_bytes(data[pos + 1 : pos + 3], "big")
        record_len = int.from_bytes(data[pos + 3 : pos + 5], "big")
        if content_type != _CONTENT_TYPE_HANDSHAKE:
            raise ClientHelloError(
                f"TLS record content type {content_type}, expected handshake (22)"
            )
        if record_version >> 8 != 3:
            raise ClientHelloError(f"TLS record version 0x{record_version:04x}")
        if record_len == 0 or record_len > _MAX_RECORD_LEN:
            raise ClientHelloError(f"TLS record length {record_len} out of range")
        pos += _RECORD_HEADER_LEN
        if len(data) - pos < record_len:
            raise IncompleteClientHelloError("TLS record body truncated")
        handshake += data[pos : pos + record_len]
        pos += record_len

    if len(handshake) != 4 + msg_len or pos != len(data):
        raise ClientHelloError("unexpected data after the ClientHello")
    return bytes(handshake[4:])


def parse_extensions(body: bytes) -> dict[int, bytes]:
    """Parse a ClientHello body (RFC 8446, section 4.1.2) into its extensions."""
    reader = _Reader(body, "ClientHello")
    legacy_version = reader.uint(2, "legacy_version")
    if legacy_version != 0x0303:
        raise ClientHelloError(f"ClientHello legacy_version 0x{legacy_version:04x}")
    reader.take(32, "random")
    if len(reader.vector(1, "legacy_session_id")) > 32:
        raise ClientHelloError("ClientHello legacy_session_id longer than 32 bytes")
    cipher_suites = reader.vector(2, "cipher_suites")
    if not cipher_suites or len(cipher_suites) % 2:
        raise ClientHelloError("ClientHello cipher_suites has an invalid length")
    if not reader.vector(1, "legacy_compression_methods"):
        raise ClientHelloError("ClientHello offers no compression methods")
    ext_reader = _Reader(reader.vector(2, "extensions"), "ClientHello extensions")
    reader.expect_end()

    extensions: dict[int, bytes] = {}
    while ext_reader.remaining():
        ext_type = ext_reader.uint(2, "extension type")
        ext_data = ext_reader.vector(2, f"extension {ext_type}")
        if ext_type in extensions:
            raise ClientHelloError(f"extension {ext_type} appears twice")
        extensions[ext_type] = ext_data
    return extensions


def parse_supported_groups(ext_data: bytes) -> tuple[int, ...]:
    """Parse a ``supported_groups`` extension (RFC 8446, section 4.2.7)."""
    reader = _Reader(ext_data, "supported_groups")
    groups_reader = _Reader(reader.vector(2, "named_group_list"), "named_group_list")
    reader.expect_end()
    if not groups_reader.remaining() or groups_reader.remaining() % 2:
        raise ClientHelloError("supported_groups list has an invalid length")
    groups: list[int] = []
    while groups_reader.remaining():
        groups.append(groups_reader.uint(2, "named group"))
    return tuple(groups)


def parse_key_shares(ext_data: bytes) -> tuple[tuple[int, int], ...]:
    """Parse a ClientHello ``key_share`` extension (RFC 8446, section 4.2.8).

    Returns ``(group, key_exchange length)`` for each entry.
    """
    reader = _Reader(ext_data, "key_share")
    shares_reader = _Reader(reader.vector(2, "client_shares"), "client_shares")
    reader.expect_end()
    shares: list[tuple[int, int]] = []
    while shares_reader.remaining():
        group = shares_reader.uint(2, "key share group")
        key_exchange = shares_reader.vector(2, f"key_exchange for 0x{group:04x}")
        if not key_exchange:
            raise ClientHelloError(f"empty key_exchange for 0x{group:04x}")
        if any(existing == group for existing, _ in shares):
            raise ClientHelloError(f"two key shares for 0x{group:04x}")
        shares.append((group, len(key_exchange)))
    return tuple(shares)


def summarise_client_hello(data: bytes) -> ClientHelloSummary:
    """Parse raw TLS records carrying a ClientHello into its key-exchange offer."""
    extensions = parse_extensions(extract_client_hello(data))
    groups = extensions.get(_EXT_SUPPORTED_GROUPS)
    shares = extensions.get(_EXT_KEY_SHARE)
    return ClientHelloSummary(
        supported_groups=None if groups is None else parse_supported_groups(groups),
        key_shares=None if shares is None else parse_key_shares(shares),
    )


def find_problems(summary: ClientHelloSummary) -> list[str]:
    """Return why *summary* does not offer X25519MLKEM768, or an empty list."""
    wanted = group_name(X25519MLKEM768)
    problems: list[str] = []
    if summary.supported_groups is None:
        problems.append("the ClientHello has no supported_groups extension")
    elif X25519MLKEM768 not in summary.supported_groups:
        problems.append(f"supported_groups does not list {wanted}")
    if summary.key_shares is None:
        problems.append("the ClientHello has no key_share extension")
    else:
        lengths = dict(summary.key_shares)
        if X25519MLKEM768 not in lengths:
            problems.append(f"key_share has no entry for {wanted}")
        elif lengths[X25519MLKEM768] != X25519MLKEM768_KEY_SHARE_LEN:
            problems.append(
                f"the {wanted} key share is {lengths[X25519MLKEM768]} bytes, "
                f"expected {X25519MLKEM768_KEY_SHARE_LEN}"
            )
    return problems


def _recv_client_hello(conn: socket.socket) -> bytes:
    """Read from *conn* until it holds one complete ClientHello."""
    data = b""
    while True:
        try:
            extract_client_hello(data)
            return data
        except IncompleteClientHelloError:
            pass
        chunk = conn.recv(65536)
        if not chunk:
            raise ClientHelloError("connection closed before the ClientHello ended")
        data += chunk


def capture_client_hello(context: ssl.SSLContext, timeout: float = 10.0) -> bytes:
    """Return the raw TLS records of the ClientHello *context* sends.

    The handshake is started against a loopback listener that never answers;
    the client is non-blocking, so it sends its ClientHello and stops there.
    """
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(timeout)
        port = listener.getsockname()[1]
        raw_client = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        with context.wrap_socket(
            raw_client, server_hostname="localhost", do_handshake_on_connect=False
        ) as client:
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(timeout)
                client.setblocking(False)
                try:
                    client.do_handshake()
                except ssl.SSLWantReadError:
                    pass  # ClientHello sent; the client now waits for a ServerHello.
                return _recv_client_hello(conn)


def main() -> int:
    problems: list[str] = []
    print(f"OpenSSL: {ssl.OPENSSL_VERSION}")
    if tuple(ssl.OPENSSL_VERSION_INFO[:2]) < MIN_OPENSSL:
        problems.append(
            f"OpenSSL {MIN_OPENSSL[0]}.{MIN_OPENSSL[1]} or later is required"
        )

    try:
        summary = summarise_client_hello(
            capture_client_hello(ssl.create_default_context())
        )
    except (ClientHelloError, OSError) as exc:
        problems.append(f"could not capture the ClientHello: {exc}")
    else:
        groups = summary.supported_groups or ()
        shares = summary.key_shares or ()
        print("supported_groups: " + ", ".join(group_name(g) for g in groups))
        print(
            "key_share: " + ", ".join(f"{group_name(g)} [{n} bytes]" for g, n in shares)
        )
        problems.extend(find_problems(summary))

    if problems:
        for problem in problems:
            print(f"FAIL: {problem}", file=sys.stderr)
        return 1
    print(
        f"OK: the default TLS client offers {group_name(X25519MLKEM768)} "
        "with a key share"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
