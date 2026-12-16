"""Tests for common.retry."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
import openai
import pytest
import structlog

from common.retry import _sleep_backoff, retry


class _FakeSettings:
    """The two settings the ``@retry`` decorator reads."""

    def __init__(self, max_retries: int = 3, max_backoff: int = 30):
        self.MAX_RETRIES = max_retries
        self.MAX_RETRY_BACKOFF_SECONDS = max_backoff


class _Client:
    """Dummy class that hosts retry-decorated methods."""

    def __init__(self, settings: _FakeSettings | None = None):
        self.settings = settings or _FakeSettings()
        self._call_count = 0

    @retry(retryable_exceptions=(ConnectionError, TimeoutError))
    def flaky(self, value: str) -> str:
        """Flaky method that may raise ConnectionError."""
        self._call_count += 1
        return value

    @retry(retryable_exceptions=(ConnectionError,))
    def only_connection(self) -> str:
        self._call_count += 1
        return "ok"


class TestSuccessFirstAttempt:
    def test_returns_value_immediately(self):
        client = _Client()
        result = client.flaky("hello")
        assert result == "hello"
        assert client._call_count == 1


class TestRetryAfterTransientFailure:
    @patch("common.retry._sleep_backoff")
    def test_retries_then_succeeds(self, mock_sleep):
        call_count = 0

        def side_effect(self_inner, value):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("transient")
            return value

        with patch.object(
            _Client,
            "flaky",
            retry(retryable_exceptions=(ConnectionError, TimeoutError))(side_effect),
        ):
            c = _Client(_FakeSettings(max_retries=5))
            result = c.flaky("world")

        assert result == "world"
        assert call_count == 3
        assert mock_sleep.call_count == 2

    @patch("common.retry._sleep_backoff")
    def test_succeeds_on_last_attempt(self, mock_sleep):
        attempts = []

        def fragile(self_inner):
            attempts.append(1)
            if len(attempts) < 3:
                raise ConnectionError("oops")
            return "done"

        decorated = retry(retryable_exceptions=(ConnectionError,))(fragile)
        client = _Client(_FakeSettings(max_retries=3))
        result = decorated(client)

        assert result == "done"
        assert len(attempts) == 3


class TestExhaustedRetries:
    @patch("common.retry._sleep_backoff")
    def test_raises_after_all_retries(self, mock_sleep):
        def always_fail(self_inner):
            raise ConnectionError("persistent")

        decorated = retry(retryable_exceptions=(ConnectionError,))(always_fail)
        client = _Client(_FakeSettings(max_retries=3))

        with pytest.raises(ConnectionError, match="persistent"):
            decorated(client)

        assert mock_sleep.call_count == 2  # sleeps between attempts 1-2, 2-3


class TestInvalidMaxRetries:
    def test_zero_retries_raises(self):
        client = _Client(_FakeSettings(max_retries=0))
        with pytest.raises(ValueError, match="MAX_RETRIES must be >= 1"):
            client.flaky("x")

    def test_negative_retries_raises(self):
        client = _Client(_FakeSettings(max_retries=-1))
        with pytest.raises(ValueError, match="MAX_RETRIES must be >= 1"):
            client.flaky("x")


class TestExceptionFiltering:
    def test_non_retryable_exception_propagates_immediately(self):
        call_count = 0

        def raise_value_error(self_inner):
            nonlocal call_count
            call_count += 1
            raise ValueError("not retryable")

        decorated = retry(retryable_exceptions=(ConnectionError,))(raise_value_error)
        client = _Client(_FakeSettings(max_retries=5))

        with pytest.raises(ValueError, match="not retryable"):
            decorated(client)

        assert call_count == 1  # no retry attempted

    @patch("common.retry._sleep_backoff")
    def test_retryable_timeout_error(self, mock_sleep):
        attempts = []

        def raise_timeout(self_inner, value):
            attempts.append(1)
            if len(attempts) < 2:
                raise TimeoutError("timeout")
            return value

        decorated = retry(retryable_exceptions=(ConnectionError, TimeoutError))(
            raise_timeout
        )
        client = _Client(_FakeSettings(max_retries=3))
        result = decorated(client, "ok")
        assert result == "ok"
        assert len(attempts) == 2


class TestSleepBackoff:
    @patch("common.retry.time.sleep")
    @patch("common.retry.random.uniform", return_value=1.0)
    def test_exponential_base(self, mock_uniform, mock_sleep):
        """With jitter fixed at 1.0, delay = 2^attempt."""
        settings = _FakeSettings(max_retries=5, max_backoff=1000)
        _sleep_backoff(1, settings)
        mock_sleep.assert_called_once()
        delay = mock_sleep.call_args[0][0]
        assert delay == pytest.approx(2.0)  # 2^1 * 1.0

    @patch("common.retry.time.sleep")
    @patch("common.retry.random.uniform", return_value=1.0)
    def test_exponential_attempt_3(self, mock_uniform, mock_sleep):
        settings = _FakeSettings(max_retries=5, max_backoff=1000)
        _sleep_backoff(3, settings)
        delay = mock_sleep.call_args[0][0]
        assert delay == pytest.approx(8.0)  # 2^3 * 1.0

    @patch("common.retry.time.sleep")
    @patch("common.retry.random.uniform", return_value=0.8)
    def test_jitter_lower_bound(self, mock_uniform, mock_sleep):
        settings = _FakeSettings(max_retries=5, max_backoff=1000)
        _sleep_backoff(2, settings)
        delay = mock_sleep.call_args[0][0]
        assert delay == pytest.approx(3.2)  # 2^2 * 0.8

    @patch("common.retry.time.sleep")
    @patch("common.retry.random.uniform", return_value=1.2)
    def test_jitter_upper_bound(self, mock_uniform, mock_sleep):
        settings = _FakeSettings(max_retries=5, max_backoff=1000)
        _sleep_backoff(2, settings)
        delay = mock_sleep.call_args[0][0]
        assert delay == pytest.approx(4.8)  # 2^2 * 1.2

    @patch("common.retry.time.sleep")
    @patch("common.retry.random.uniform", return_value=1.0)
    def test_uniform_called_with_correct_range(self, mock_uniform, mock_sleep):
        settings = _FakeSettings(max_retries=5, max_backoff=1000)
        _sleep_backoff(1, settings)
        mock_uniform.assert_called_once_with(0.8, 1.2)


class TestBackoffCap:
    @patch("common.retry.time.sleep")
    @patch("common.retry.random.uniform", return_value=1.0)
    def test_delay_capped(self, mock_uniform, mock_sleep):
        settings = _FakeSettings(max_retries=20, max_backoff=10)
        _sleep_backoff(10, settings)  # 2^10 = 1024, capped to 10
        delay = mock_sleep.call_args[0][0]
        assert delay == 10.0

    @patch("common.retry.time.sleep")
    @patch("common.retry.random.uniform", return_value=1.2)
    def test_delay_capped_with_jitter(self, mock_uniform, mock_sleep):
        settings = _FakeSettings(max_retries=20, max_backoff=5)
        _sleep_backoff(8, settings)  # 2^8 * 1.2 = 307.2, capped to 5
        delay = mock_sleep.call_args[0][0]
        assert delay == 5.0


class TestWraps:
    def test_function_name_preserved(self):
        assert _Client.flaky.__name__ == "flaky"

    def test_docstring_preserved(self):
        assert "Flaky method" in (_Client.flaky.__doc__ or "")


class TestAttemptFailureLog:
    @patch("common.retry._sleep_backoff")
    def test_failed_attempt_log_names_the_error_without_its_message(self, _sleep):
        calls = iter([httpx.ConnectError("SENTINEL"), "ok"])

        class _HttpClient:
            settings = _FakeSettings()

            @retry(retryable_exceptions=(httpx.ConnectError,))
            def call(self) -> str:
                outcome = next(calls)
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

        with structlog.testing.capture_logs() as captured:
            assert _HttpClient().call() == "ok"

        failed = [e for e in captured if e["event"] == "retry.attempt_failed"]
        assert failed[0]["error"] == "ConnectError"
        assert "SENTINEL" not in repr(captured)


class TestOutOfCredit:
    @patch("common.retry._sleep_backoff")
    def test_an_insufficient_quota_429_is_raised_without_a_retry(self, mock_sleep):
        calls = 0

        class _Provider:
            settings = _FakeSettings(max_retries=3)

            @retry(retryable_exceptions=(openai.RateLimitError,))
            def call(self) -> None:
                nonlocal calls
                calls += 1
                raise openai.RateLimitError(
                    message="You exceeded your current quota",
                    response=MagicMock(status_code=429, headers={}),
                    body={"code": "insufficient_quota"},
                )

        with pytest.raises(openai.RateLimitError):
            _Provider().call()

        assert calls == 1
        mock_sleep.assert_not_called()


class _Clock:
    """A monotonic clock that only moves when the code sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _TimingOut:
    """Each try takes its whole timeout, then times out."""

    def __init__(self, clock: _Clock) -> None:
        self.settings = _FakeSettings(max_retries=5, max_backoff=30)
        self.clock = clock
        self.timeouts: list[float] = []

    @retry(retryable_exceptions=(TimeoutError,))
    def call(self, timeout: float) -> str:
        self.timeouts.append(timeout)
        self.clock.now += timeout
        raise TimeoutError


def test_retries_end_by_the_deadline_when_the_provider_keeps_timing_out():
    clock = _Clock()
    client = _TimingOut(clock)
    deadline = clock.now + 15

    with (
        patch("common.retry.time", clock),
        patch("common.retry.random.uniform", return_value=1.0),
        pytest.raises(TimeoutError),
    ):
        client.call(timeout=6, deadline=deadline)

    assert clock.now <= deadline
    assert len(client.timeouts) > 1
    assert all(t <= 6 for t in client.timeouts)


def test_no_retry_starts_with_under_the_floor_left():
    clock = _Clock()
    client = _TimingOut(clock)

    with patch("common.retry.time", clock), pytest.raises(TimeoutError):
        client.call(timeout=0.5, deadline=clock.now + 1.2)

    assert client.timeouts == [0.5]


def test_without_a_deadline_every_retry_keeps_its_own_timeout():
    clock = _Clock()
    client = _TimingOut(clock)

    with (
        patch("common.retry.time", clock),
        patch("common.retry.random.uniform", return_value=1.0),
        pytest.raises(TimeoutError),
    ):
        client.call(timeout=60)

    assert client.timeouts == [60] * 5
