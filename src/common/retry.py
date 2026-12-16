"""Retry decorator with exponential backoff and jitter."""

from __future__ import annotations

import random
import time
from functools import wraps
from typing import Any, Callable, TypeVar

import structlog

from .redaction import describe_error

log = structlog.get_logger(__name__)
T = TypeVar("T")


# The shortest time worth starting another try in, in seconds.
_TRY_FLOOR_SECONDS = 1.0


def retry(
    retryable_exceptions: tuple[type[Exception], ...],
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Retry an instance method on transient exceptions.

    The decorated method's owner must expose a ``settings`` attribute with
    ``MAX_RETRIES: int`` and ``MAX_RETRY_BACKOFF_SECONDS: int``.

    An OpenAI ``insufficient_quota`` 429 is raised at once although it is a
    rate-limit error: no wait refills an empty account.

    A caller may pass ``deadline`` (a :func:`time.monotonic` time; it is not
    handed on to the method). Then no retry starts with under a second left,
    each retry's ``timeout`` keyword is held to what is left, and a backoff
    sleep never runs past the deadline. Without one, nothing changes.
    """

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @wraps(func)
        def wrapper(self: Any, *args: object, **kwargs: object) -> T:
            settings = self.settings
            if settings.MAX_RETRIES < 1:
                raise ValueError("MAX_RETRIES must be >= 1")
            deadline = kwargs.pop("deadline", None)
            own_timeout = kwargs.get("timeout")

            # The final attempt runs outside the loop so its exception propagates.
            for attempt in range(1, settings.MAX_RETRIES):
                try:
                    return func(self, *args, **kwargs)
                except retryable_exceptions as exc:
                    if getattr(exc, "code", None) == "insufficient_quota":
                        raise
                    log.warning(
                        "retry.attempt_failed",
                        func_name=func.__name__,
                        error=describe_error(exc),
                        attempt=attempt,
                        max_retries=settings.MAX_RETRIES,
                    )
                    if isinstance(deadline, int | float):
                        left = deadline - time.monotonic()
                        if left < _TRY_FLOOR_SECONDS:
                            raise
                        _sleep_backoff(
                            attempt, settings, limit=left - _TRY_FLOOR_SECONDS
                        )
                        left = deadline - time.monotonic()
                        if isinstance(own_timeout, int | float):
                            kwargs["timeout"] = max(
                                _TRY_FLOOR_SECONDS, min(left, own_timeout)
                            )
                    else:
                        _sleep_backoff(attempt, settings)

            try:
                return func(self, *args, **kwargs)
            except retryable_exceptions:
                log.exception(
                    "retry.exhausted",
                    func_name=func.__name__,
                    attempt=settings.MAX_RETRIES,
                )
                raise

        return wrapper

    return decorator


def _sleep_backoff(attempt: int, settings: Any, limit: float | None = None) -> None:
    delay = (2**attempt) * random.uniform(0.8, 1.2)
    delay = min(delay, settings.MAX_RETRY_BACKOFF_SECONDS)
    if limit is not None:
        delay = min(delay, limit)
    time.sleep(delay)
