"""Shared startup sequences for the project's entry points.

:func:`bootstrap_process` is the per-process startup run by every daemon and by
the search server::

    1. Settings          – parse and validate environment variables
    2. Logging           – configure structlog / stdlib logging, then log the
                           linked OpenSSL version (:mod:`common.tls`)
    3. Libraries         – initialise the OpenAI client (``_openai_holder``)
    4. Signal handlers   – register SIGTERM / SIGINT
    5. Concurrency       – ``llm_limiter.init()``

:func:`bootstrap_daemon` extends it with the steps a tag daemon also needs::

    6. Paperless client
    7. Preflight checks  – verify Paperless-ngx connectivity and tags
    8. Stale-lock recovery

Steps 3 and 5 initialise singletons that raise ``RuntimeError`` if used before
init, so the order is fixed and defined only here.

A daemon started before its secrets are saved, or while Paperless is down,
waits with :class:`StatusWait` and retries instead of exiting, so it never
restart-loops; its heartbeat says what it waits for.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import structlog

from appdb.connection import connect as connect_app_db

from .concurrency import llm_limiter
from .config import (
    NotConfiguredError,
    Settings,
    app_db_path_from_env,
    current_settings,
    current_settings_or_placeholder,
)
from .heartbeat import Heartbeat
from .library_setup import setup_libraries
from .logging_config import configure_logging
from .paperless import PaperlessClient
from .preflight import PreflightError, run_preflight_checks
from .shutdown import is_shutdown_requested, register_signal_handlers, wait_for_shutdown
from .stale_lock import recover_stale_locks
from .tls import log_openssl_version

log = structlog.get_logger(__name__)

WAIT_INITIAL_SECONDS: float = 5.0
# Well inside the 90 s stale-after window, so a waiting daemon never reads as
# stopped.
WAIT_MAX_SECONDS: float = 30.0


def bootstrap_process(*, allow_unconfigured: bool = False) -> Settings:
    """Run the per-process startup shared by every entry point.

    Returns the initial settings snapshot; consumers that must see later config
    changes call :func:`~common.config.current_settings` again at a safe
    boundary.

    With *allow_unconfigured*, unset required secrets do not raise: the
    returned settings hold placeholders (see
    :func:`~common.config.current_settings_or_placeholder`) and the libraries
    are left uninitialised until the caller has real settings.

    Raises:
        NotConfiguredError: Required secrets are unset and *allow_unconfigured*
            is false.
        ValueError: A configuration value is invalid.
    """
    if allow_unconfigured:
        settings, missing = current_settings_or_placeholder()
    else:
        settings, missing = current_settings(), []
    configure_logging(settings)
    log_openssl_version()
    if missing:
        log.warning(
            "Not configured yet; set the missing values in Settings", missing=missing
        )
    else:
        setup_libraries(settings)
    register_signal_handlers()
    llm_limiter.init(settings.LLM_MAX_CONCURRENT)
    return settings


class StatusWait:
    """Capped exponential backoff that keeps a waiting daemon's status fresh.

    Each :meth:`pause` writes its detail to the daemon's heartbeat, then sleeps
    the next step. The ``app.db`` connection is opened on the first pause, so a
    daemon that never waits opens none. Call :meth:`close` when done.
    """

    def __init__(
        self,
        daemon_name: str,
        app_db_path: str | None = None,
        *,
        initial_seconds: float = WAIT_INITIAL_SECONDS,
        max_seconds: float = WAIT_MAX_SECONDS,
    ) -> None:
        self._daemon_name = daemon_name
        self._app_db_path = app_db_path
        self._delay = initial_seconds
        self._max_seconds = max_seconds
        self._conn: sqlite3.Connection | None = None
        self._heartbeat: Heartbeat | None = None

    def pause(self, detail: str) -> bool:
        """Show *detail*, sleep one backoff step; False once shutdown is requested."""
        try:
            if self._heartbeat is None:
                path = self._app_db_path or app_db_path_from_env()
                self._conn = connect_app_db(path)
                self._heartbeat = Heartbeat(name=self._daemon_name, conn=self._conn)
            self._heartbeat.beat(detail=detail)
        except (sqlite3.Error, OSError) as exc:
            # The status line is a courtesy: keep waiting without it.
            log.warning("Status not written while waiting", error=str(exc))
        wait_for_shutdown(self._delay)
        self._delay = min(self._delay * 2, self._max_seconds)
        return not is_shutdown_requested()

    def close(self) -> None:
        """Close the heartbeat connection, if a pause opened one."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None
            self._heartbeat = None


def wait_for_settings(
    daemon_name: str, app_db_path: str | None = None
) -> Settings | None:
    """Return the settings once every required secret is set.

    Re-reads ``app.db`` with backoff while secrets are unset, showing
    ``waiting for configuration: <keys>`` as the daemon's status. Returns at
    once when already configured, and ``None`` if shutdown is requested first.

    Raises:
        ValueError: A configuration error other than an unset secret.
    """
    wait = StatusWait(daemon_name, app_db_path)
    try:
        return _await_settings(wait, app_db_path)
    finally:
        wait.close()


def _await_settings(wait: StatusWait, app_db_path: str | None) -> Settings | None:
    """:func:`wait_for_settings` on a caller's :class:`StatusWait`."""
    reported: tuple[str, ...] = ()
    while True:
        try:
            return current_settings(app_db_path)
        except NotConfiguredError as exc:
            if exc.missing != reported:
                reported = exc.missing
                log.warning("Waiting for configuration", missing=list(exc.missing))
            if not wait.pause(f"waiting for configuration: {', '.join(exc.missing)}"):
                return None


def bootstrap_daemon(
    *,
    get_processing_tag_id: Callable[[Settings], int | None],
    get_pre_tag_id: Callable[[Settings], int],
    name: str | None = None,
) -> tuple[Settings, PaperlessClient] | None:
    """Run the tag-daemon startup. Returns (settings, client) or None.

    The two callables pick the daemon's tag ids out of the loaded settings.
    *name* is the daemon's heartbeat name; by default the top package of the
    module the callables are defined in (``ocr``, ``classifier``).

    Waits while required secrets are unset and retries a failed preflight,
    both with backoff, so a first start before setup or a Paperless outage
    never exits. Returns ``None`` on any other configuration error, or when
    shutdown is requested while waiting.
    """
    try:
        initial = bootstrap_process(allow_unconfigured=True)
    except ValueError as exc:
        log.error("Configuration error", error=str(exc))
        return None

    wait = StatusWait(name or get_processing_tag_id.__module__.split(".")[0])
    try:
        return _bootstrap_until_ready(
            initial,
            wait,
            get_processing_tag_id=get_processing_tag_id,
            get_pre_tag_id=get_pre_tag_id,
        )
    finally:
        wait.close()


def _bootstrap_until_ready(
    initial: Settings,
    wait: StatusWait,
    *,
    get_processing_tag_id: Callable[[Settings], int | None],
    get_pre_tag_id: Callable[[Settings], int],
) -> tuple[Settings, PaperlessClient] | None:
    """Wait for settings and a passing preflight, then recover stale locks."""
    settings = initial
    while True:
        try:
            latest = _await_settings(wait, None)
            if latest is None:
                return None
            # bootstrap_process set the libraries up for *initial* only when
            # it was configured; set them up again for any newer settings.
            if latest is not settings:
                setup_libraries(latest)
                llm_limiter.init(latest.LLM_MAX_CONCURRENT)
        except ValueError as exc:
            log.error("Configuration error", error=str(exc))
            return None
        settings = latest

        client = PaperlessClient(settings)
        try:
            run_preflight_checks(settings, client)
            break
        except PreflightError as exc:
            log.error("Preflight check failed; retrying", error=str(exc))
            client.close()
            if not wait.pause(f"retrying after error: {exc}"):
                return None

    recover_stale_locks(
        client,
        processing_tag_id=get_processing_tag_id(settings),
        pre_tag_id=get_pre_tag_id(settings),
    )

    return settings, client
