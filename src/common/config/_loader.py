"""The ``app.db``-backed Settings loader and the version-keyed hot-load accessor.

:func:`load_settings` is the one-shot startup loader; :func:`current_settings`
is called at a safe boundary to pick up saved configuration without a restart.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Mapping

from ._catalogue import CONFIG_KEYS
from ._parsers import _get_str_env
from ._settings import (
    _DEFAULT_APP_DB_PATH,
    NotConfiguredError,
    Settings,
    _build_settings,
    _build_settings_reporting_missing,
)


def load_settings(app_db_path: str) -> Settings:
    """Build a validated :class:`Settings` from ``app.db`` and the environment.

    For each key a table value wins, then an environment variable, then the
    default. An empty table is first seeded from the environment, so an
    env-configured deployment keeps working and becomes editable in Settings.

    Secrets stored in clear are encrypted first when an encryption key is
    configured (see :func:`appdb.config.encrypt_plaintext_secrets`).

    Raises:
        NotConfiguredError: Required secrets are unset; it names them.
        ValueError: A value fails validation; the message names the key. Also
            a malformed encryption key, or a stored secret that does not
            decrypt with it.
        appdb.migrations.AppDbError: ``app.db`` was written by newer code.
    """
    # Deferred so a plain `import common.config` does not import appdb.
    from appdb import config as config_store  # noqa: PLC0415
    from appdb.connection import connect  # noqa: PLC0415
    from appdb.schema import ensure_schema  # noqa: PLC0415

    conn = connect(app_db_path)
    try:
        ensure_schema(conn)
        config_store.seed_from_env(conn, environ=os.environ, keys=set(CONFIG_KEYS))
        config_store.encrypt_plaintext_secrets(conn)
        stored = config_store.get_all(conn)
    finally:
        conn.close()

    merged: dict[str, str] = dict(os.environ)
    merged.update(stored)
    # Settings.APP_DB_PATH must be the path actually used, set in env or not.
    merged["APP_DB_PATH"] = app_db_path
    return _build_settings(merged)


# app.db path -> (config_version, Settings). Rebuilt only when the version
# moves, so a polling daemon pays one cheap SELECT per check.
_SETTINGS_CACHE: dict[str, tuple[int, Settings]] = {}


# Serialises rebuilds so concurrent callers on a new version build Settings once;
# the lookup path stays lock-free.
_SETTINGS_CACHE_LOCK = threading.Lock()


def app_db_path_from_env() -> str:
    """Return ``APP_DB_PATH`` from the environment; unset or blank is the default.

    A blank path would open a private temporary database, so every process
    would get its own empty config.
    """
    return _get_str_env(os.environ, "APP_DB_PATH", _DEFAULT_APP_DB_PATH)


def _resolve_app_db_path(app_db_path: str | None) -> str:
    """Resolve *app_db_path* to the path that will be used as the cache key."""
    return app_db_path if app_db_path is not None else app_db_path_from_env()


# Same, for a config that leaves required secrets unset: the placeholder
# Settings and, per unset secret, the message naming it. An app.db path sits in
# at most one of the two caches.
_UNCONFIGURED_CACHE: dict[str, tuple[int, Settings, dict[str, str]]] = {}


def _cached(resolved: str, version: int) -> tuple[int, Settings, dict[str, str]] | None:
    """Return the cached build of *resolved* at *version*, if there is one."""
    configured = _SETTINGS_CACHE.get(resolved)
    if configured is not None and configured[0] == version:
        return configured[0], configured[1], {}
    unconfigured = _UNCONFIGURED_CACHE.get(resolved)
    if unconfigured is not None and unconfigured[0] == version:
        return unconfigured
    return None


def _hot_load(resolved: str) -> tuple[int, Settings]:
    """Return ``(version, settings)``, refusing a config with unset secrets.

    Raises:
        NotConfiguredError: Required secrets are unset; it names them.
    """
    version, settings, missing = _hot_load_lenient(resolved)
    if missing:
        raise NotConfiguredError(missing)
    return version, settings


def _hot_load_lenient(resolved: str) -> tuple[int, Settings, dict[str, str]]:
    """Snapshot, check the cache, and rebuild under the lock if needed.

    Returns ``(version, settings, missing)`` built from one ``BEGIN DEFERRED``
    snapshot, so they always match. *missing* maps each unset required secret
    to the message naming it; the settings hold a placeholder for each.
    """
    from appdb import config as config_store  # noqa: PLC0415
    from appdb.connection import connect  # noqa: PLC0415
    from appdb.schema import ensure_schema  # noqa: PLC0415

    # The snapshot also captures the data a rebuild needs, so the rebuild never
    # re-opens the DB and cannot pair a version with other data.
    conn = connect(resolved)
    try:
        ensure_schema(conn)
        version, config_table = config_store.snapshot_config_with_version(conn)
    finally:
        conn.close()

    cached = _cached(resolved, version)
    if cached is not None:
        return cached

    # Re-check under the lock: another caller may have rebuilt while we waited.
    with _SETTINGS_CACHE_LOCK:
        cached = _cached(resolved, version)
        if cached is not None:
            return cached
        first_load = (
            resolved not in _SETTINGS_CACHE and resolved not in _UNCONFIGURED_CACHE
        )

        if not config_table:
            # Seeding bumps config_version, so re-snapshot to key the cache on
            # the post-seed version. On a fresh deployment every process may
            # seed at once; that is only safe because seed_from_env is
            # idempotent (no-op once a row exists, upsert writes). Keep it so.
            conn = connect(resolved)
            try:
                config_store.seed_from_env(
                    conn, environ=os.environ, keys=set(CONFIG_KEYS)
                )
                version, config_table = config_store.snapshot_config_with_version(conn)
            finally:
                conn.close()

        if first_load:
            # First load in this process: encrypt any secret stored in clear
            # before a key was configured, or warn once that none is. Every
            # process may do this at once; encrypt_plaintext_secrets is
            # idempotent and leaves the plain values, and so config_version
            # and this snapshot, unchanged.
            conn = connect(resolved)
            try:
                config_store.encrypt_plaintext_secrets(conn)
            finally:
                conn.close()

        settings, missing = _build_settings_reporting_missing(
            _merge_environment(config_table, resolved)
        )
        if missing:
            _SETTINGS_CACHE.pop(resolved, None)
            _UNCONFIGURED_CACHE[resolved] = (version, settings, missing)
        else:
            _UNCONFIGURED_CACHE.pop(resolved, None)
            _SETTINGS_CACHE[resolved] = (version, settings)
        return version, settings, missing


def current_settings(app_db_path: str | None = None) -> Settings:
    """Return the up-to-date :class:`Settings`, rebuilding it on a config change.

    Called at a safe boundary (a daemon's poll loop, the search server per
    request). Cheap: one snapshot read, and the cached :class:`Settings` is
    returned unless ``config_version`` has moved. The shared ``config_version``
    row is the only cross-process signal. *app_db_path* defaults to
    ``APP_DB_PATH``; tests pass a temp file.

    Raises:
        NotConfiguredError: Required secrets are unset; it names them.
        ValueError: A stored value fails validation, or a stored secret cannot
            be decrypted (same as :func:`load_settings`).
        appdb.migrations.AppDbError: ``app.db`` was written by newer code.
    """
    _, settings = _hot_load(_resolve_app_db_path(app_db_path))
    return settings


def current_settings_or_placeholder(
    app_db_path: str | None = None,
) -> tuple[Settings, list[str]]:
    """Return the up-to-date :class:`Settings` and the required secrets unset.

    Like :func:`current_settings`, but an unset required secret does not
    raise: it is listed, and the settings hold
    :data:`~common.config.UNCONFIGURED_PLACEHOLDER` in its place. The list is
    empty once configured. For the search server, which must serve setup and
    Settings before the secrets are saved; never build a client from the
    placeholder settings.

    Raises:
        ValueError: A value other than a required secret fails validation, or
            a stored secret cannot be decrypted.
        appdb.migrations.AppDbError: ``app.db`` was written by newer code.
    """
    _, settings, missing = _hot_load_lenient(_resolve_app_db_path(app_db_path))
    return settings, list(missing)


def current_settings_with_version(
    app_db_path: str | None = None,
) -> tuple[int, Settings]:
    """Return ``(config_version, Settings)`` atomically, rebuilding on change.

    For callers that key a downstream cache on the version (e.g.
    :func:`search.api._resolve_search_core`): the version is the one the
    settings were built from, so a concurrent write cannot leave a newer version
    stuck to a cache entry built from older settings.
    """
    return _hot_load(_resolve_app_db_path(app_db_path))


def _merge_environment(
    config_table: Mapping[str, str], app_db_path: str
) -> dict[str, str]:
    """Layer *config_table* over ``os.environ`` for :func:`_build_settings`.

    Same merge as :func:`load_settings`: the table wins over the environment
    and ``APP_DB_PATH`` is forced to *app_db_path*.
    """
    merged: dict[str, str] = dict(os.environ)
    merged.update(config_table)
    merged["APP_DB_PATH"] = app_db_path
    return merged
