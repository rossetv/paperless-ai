"""In-process failed-login throttle for ``POST /api/auth/login``.

argon2id's per-verify cost alone does not stop a sustained online guessing
campaign, so three failure counters are kept and a login is denied (429, before
any argon2 work) if any is locked:

- per (client address, username): the single-source case;
- per username, ignoring the address: a trusted peer (any peer, if
  ``SEARCH_FORWARDED_ALLOW_IPS`` is ``"*"``) can rotate ``X-Forwarded-For`` and
  get a fresh per-address key on every request. Its threshold is higher so a
  user behind a shared NAT is not locked out as eagerly as a lone attacker.
  An address that has signed in as that username is exempt from it, so others'
  failures cannot lock the owner out.
- per client address, across usernames. Only kept for an address that can be
  trusted: one inside ``SEARCH_FORWARDED_ALLOW_IPS`` is a proxy (or, with
  ``"*"``, may be forged), and locking it would lock everyone behind it. A
  success does not clear it, or one valid account could keep resetting it;
  instead a username that has signed in from that address is exempt from it.

An address is an IPv4 address or the /64 holding an IPv6 one, since one IPv6
host usually controls a whole /64. Only repeated failures inside the rolling
window accrue; an attempt still being checked counts toward the limit too. The
counters are process-local, which is correct for this single-process server but
would not be shared across replicas.
"""

from __future__ import annotations

import ipaddress
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

#: An :class:`AttemptKey` for the per-(IP, username) map, a ``str`` username for
#: the per-username map.
_K = TypeVar("_K")

#: In-window failures tolerated for one (client IP, username) before it locks.
_MAX_FAILURES_BEFORE_LOCKOUT = 5
#: In-window failures tolerated for one username across all IPs.
_MAX_FAILURES_PER_USERNAME = 20
#: In-window failures tolerated for one client address across all usernames.
_MAX_FAILURES_PER_ADDRESS = 30
#: Rolling window (seconds); a slow trickle of wrong guesses never trips a lock.
_FAILURE_WINDOW_SECONDS = 900
#: How long (seconds) a key stays locked once it trips.
_LOCKOUT_SECONDS = 900
#: Memory-leak guard, not a tuning knob; oldest unlocked keys are evicted first.
_MAX_TRACKED_KEYS = 4096
#: How long (seconds) a sign-in exempts its address; addresses get reassigned.
_SIGNED_IN_SECONDS = 30 * 24 * 3600


@dataclass(frozen=True, slots=True)
class AttemptKey:
    """The identity a login throttle counts against.

    The username is an account identifier, not a secret, so it is safe to log.

    Attributes:
        client_ip: The caller's address (an IPv6 one as its /64), the raw value
            when it is not an IP, or ``""`` when it cannot be determined.
        username: Case-folded so case variants of one account share a counter.
        address: The key of the per-address counter, or ``None`` when that
            counter does not apply to this caller.
    """

    client_ip: str
    username: str
    address: str | None = None


_IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


def _parse_ip(client_ip: str) -> _IPAddress | None:
    """*client_ip* as an address, an IPv4-mapped IPv6 one unwrapped; else ``None``."""
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_forwarding_peer(ip: _IPAddress, forwarded_allow_ips: str) -> bool:
    """Whether *ip* is trusted to forward for others (every peer is, with ``"*"``).

    *forwarded_allow_ips* has the form of ``SEARCH_FORWARDED_ALLOW_IPS``:
    comma-separated addresses and networks. An entry that is neither is
    skipped, as it names no IP peer.
    """
    for entry in forwarded_allow_ips.split(","):
        entry = entry.strip()
        if entry == "*":
            return True
        try:
            if ip in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def build_attempt_key(
    *, client_ip: str | None, username: str, forwarded_allow_ips: str
) -> AttemptKey:
    """Build an :class:`AttemptKey` from a request's IP and submitted username.

    *forwarded_allow_ips* is the startup ``SEARCH_FORWARDED_ALLOW_IPS``, the
    value the server's proxy-header handling uses.
    """
    ip = _parse_ip(client_ip or "")
    if ip is None:
        return AttemptKey(client_ip=client_ip or "", username=username.casefold())
    if isinstance(ip, ipaddress.IPv6Address):
        grouped = str(ipaddress.IPv6Network((ip, 64), strict=False))
    else:
        grouped = str(ip)
    return AttemptKey(
        client_ip=grouped,
        username=username.casefold(),
        address=None if _is_forwarding_peer(ip, forwarded_allow_ips) else grouped,
    )


@dataclass
class _AttemptRecord:
    """Per-key throttle state.

    Attributes:
        failure_times: Monotonic timestamps of in-window failures, oldest first.
        locked_until: Monotonic time the lockout expires, or ``None``.
    """

    failure_times: list[float]
    locked_until: float | None


def _is_record_locked(record: _AttemptRecord, now: float) -> bool:
    """Return whether *record* is locked at *now*, clearing an expired lockout."""
    if record.locked_until is None:
        return False
    if now >= record.locked_until:
        record.locked_until = None
        record.failure_times.clear()
        return False
    return True


def _would_lock(
    records: OrderedDict[_K, _AttemptRecord],
    pending: dict[_K, int],
    key: _K,
    now: float,
    *,
    threshold: int,
) -> bool:
    """Whether one more attempt for *key* is refused. The caller holds the lock.

    In-window failures and attempts under way are added up, so the limit holds
    whether the attempts come one after another or all at once.
    """
    failures = 0
    record = records.get(key)
    if record is not None:
        if _is_record_locked(record, now):
            return True
        cutoff = now - _FAILURE_WINDOW_SECONDS
        failures = sum(1 for t in record.failure_times if t > cutoff)
    return failures + pending.get(key, 0) >= threshold


def _settle(pending: dict[_K, int], key: _K) -> None:
    """Drop one attempt under way for *key*. The caller holds the lock."""
    count = pending.get(key, 0)
    if count <= 1:
        pending.pop(key, None)
    else:
        pending[key] = count - 1


def _evict_one(
    records: OrderedDict[_K, _AttemptRecord], newest: _K, now: float
) -> None:
    """Drop the oldest unlocked record other than *newest*, else the oldest.

    Unlocked records go first so a flood of throwaway keys cannot end a real
    lockout early. Cost is a scan past the locked records at the old end, at
    most the cap. The caller holds the lock.
    """
    for candidate, record in records.items():
        if candidate != newest and not _is_record_locked(record, now):
            del records[candidate]
            return
    records.popitem(last=False)


def _register_failure(
    records: OrderedDict[_K, _AttemptRecord],
    key: _K,
    now: float,
    *,
    threshold: int,
) -> None:
    """Record one in-window failure for *key* in *records*, locking on threshold.

    The caller holds the lock.
    """
    record = records.get(key)
    if record is None:
        record = _AttemptRecord(failure_times=[], locked_until=None)
        records[key] = record
    records.move_to_end(key)

    cutoff = now - _FAILURE_WINDOW_SECONDS
    record.failure_times = [t for t in record.failure_times if t > cutoff]
    record.failure_times.append(now)

    if len(record.failure_times) >= threshold:
        record.locked_until = now + _LOCKOUT_SECONDS

    while len(records) > _MAX_TRACKED_KEYS:
        _evict_one(records, key, now)


class LoginThrottle:
    """A bounded, TTL'd, thread-safe failed-login throttle.

    Both counters (see the module docstring) share one lock and use an
    ``OrderedDict`` for O(1) oldest-first eviction. A login calls
    :meth:`begin_attempt` before checking the password, then settles it with
    exactly one of :meth:`record_failure`, :meth:`record_success` or
    :meth:`abandon_attempt`. *clock* is injectable for tests.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._records: OrderedDict[AttemptKey, _AttemptRecord] = OrderedDict()
        self._username_records: OrderedDict[str, _AttemptRecord] = OrderedDict()
        # Attempts begun and not yet settled; an entry goes when it reaches zero,
        # so these stay as small as the number of logins in flight.
        self._pending: dict[AttemptKey, int] = {}
        self._username_pending: dict[str, int] = {}
        self._address_records: OrderedDict[str, _AttemptRecord] = OrderedDict()
        self._address_pending: dict[str, int] = {}
        # (address, username) pairs that have signed in, with the monotonic
        # time of their last sign-in, oldest first.
        self._signed_in: OrderedDict[tuple[str, str], float] = OrderedDict()

    def _known(self, key: AttemptKey) -> bool:
        """Whether *key*'s address has signed in as its username lately.

        Never for an address that may be forged or stand for many callers. An
        expired entry is dropped here. Caller holds the lock.
        """
        if key.address is None:
            return False
        pair = (key.address, key.username)
        signed_in_at = self._signed_in.get(pair)
        if signed_in_at is None:
            return False
        if self._clock() - signed_in_at >= _SIGNED_IN_SECONDS:
            del self._signed_in[pair]
            return False
        return True

    def _address_counted(self, key: AttemptKey) -> str | None:
        """*key*'s per-address counter key, or ``None`` when it is exempt.

        Caller holds the lock.
        """
        if self._known(key):
            return None
        return key.address

    def has_signed_in(self, key: AttemptKey) -> bool:
        """Whether *key*'s address has signed in as its username before."""
        with self._lock:
            return self._known(key)

    def begin_attempt(self, key: AttemptKey) -> bool:
        """Reserve a slot for a login attempt; ``False`` when *key* is locked.

        Called before authenticating, so a locked key costs no argon2 work. The
        check and the reservation are one step, so attempts already under way
        count toward the limit.
        """
        now = self._clock()
        with self._lock:
            if self._is_locked(key, now):
                return False
            self._pending[key] = self._pending.get(key, 0) + 1
            self._username_pending[key.username] = (
                self._username_pending.get(key.username, 0) + 1
            )
            # Counted for exempt names too, so settling never depends on
            # whether the name became exempt meanwhile.
            if key.address is not None:
                self._address_pending[key.address] = (
                    self._address_pending.get(key.address, 0) + 1
                )
            return True

    def retry_after_seconds(self, key: AttemptKey) -> int:
        """Whole seconds until *key* may try again, rounded up, at least 1.

        The longest lockout counts; with none running (the refusal
        came from attempts still under way) one second is a fair wait.
        """
        now = self._clock()
        with self._lock:
            address = self._address_counted(key)
            known = self._known(key)
            remaining = [
                record.locked_until - now
                for record in (
                    self._records.get(key),
                    None if known else self._username_records.get(key.username),
                    self._address_records.get(address) if address else None,
                )
                if record is not None and record.locked_until is not None
            ]
        return max(1, math.ceil(max(remaining, default=0)))

    def _is_locked(self, key: AttemptKey, now: float) -> bool:
        """Whether any counter refuses one more attempt. Caller holds the lock."""
        address = self._address_counted(key)
        if address is not None and _would_lock(
            self._address_records,
            self._address_pending,
            address,
            now,
            threshold=_MAX_FAILURES_PER_ADDRESS,
        ):
            return True
        if _would_lock(
            self._records,
            self._pending,
            key,
            now,
            threshold=_MAX_FAILURES_BEFORE_LOCKOUT,
        ):
            return True
        return not self._known(key) and _would_lock(
            self._username_records,
            self._username_pending,
            key.username,
            now,
            threshold=_MAX_FAILURES_PER_USERNAME,
        )

    def _settle(self, key: AttemptKey) -> None:
        """Drop one attempt under way for *key* in every map. Caller holds lock."""
        _settle(self._pending, key)
        _settle(self._username_pending, key.username)
        if key.address is not None:
            _settle(self._address_pending, key.address)

    def abandon_attempt(self, key: AttemptKey) -> None:
        """Settle an attempt that ended in an error, counting no failure."""
        with self._lock:
            self._settle(key)

    def record_failure(self, key: AttemptKey) -> None:
        """Record one failed login for *key* against every counter that applies."""
        now = self._clock()
        with self._lock:
            self._settle(key)
            address = self._address_counted(key)
            if address is not None:
                _register_failure(
                    self._address_records,
                    address,
                    now,
                    threshold=_MAX_FAILURES_PER_ADDRESS,
                )
            _register_failure(
                self._records,
                key,
                now,
                threshold=_MAX_FAILURES_BEFORE_LOCKOUT,
            )
            if not self._known(key):
                _register_failure(
                    self._username_records,
                    key.username,
                    now,
                    threshold=_MAX_FAILURES_PER_USERNAME,
                )

    def record_success(self, key: AttemptKey) -> None:
        """Clear *key*'s per-pair and per-username history.

        The per-address counter is kept; the username becomes exempt from it.
        """
        with self._lock:
            self._settle(key)
            self._records.pop(key, None)
            self._username_records.pop(key.username, None)
            if key.address is not None:
                pair = (key.address, key.username)
                self._signed_in[pair] = self._clock()
                self._signed_in.move_to_end(pair)
                while len(self._signed_in) > _MAX_TRACKED_KEYS:
                    self._signed_in.popitem(last=False)

    def size(self) -> int:
        """Return the per-(IP, username) tracked-key count (tests/observability)."""
        with self._lock:
            return len(self._records)

    def username_size(self) -> int:
        """Return the per-username tracked-key count (tests/observability)."""
        with self._lock:
            return len(self._username_records)

    def reset(self) -> None:
        """Drop every tracked key in every map — for tests, never the request path."""
        with self._lock:
            self._records.clear()
            self._username_records.clear()
            self._address_records.clear()
            self._pending.clear()
            self._username_pending.clear()
            self._address_pending.clear()
            self._signed_in.clear()


# Process-wide: a fresh instance per request would forget every prior failure.
_login_throttle: LoginThrottle | None = None
_login_throttle_lock = threading.Lock()


def get_login_throttle() -> LoginThrottle:
    """Return the process-wide :class:`LoginThrottle`, building it once."""
    global _login_throttle
    if _login_throttle is not None:
        return _login_throttle
    with _login_throttle_lock:
        if _login_throttle is None:
            _login_throttle = LoginThrottle()
        return _login_throttle


def reset_login_throttle() -> None:
    """Drop the process-wide throttle singleton — for tests only."""
    global _login_throttle
    with _login_throttle_lock:
        _login_throttle = None
