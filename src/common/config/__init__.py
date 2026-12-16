"""Configuration for every daemon and the search server.

:func:`load_settings` layers the ``app.db`` config table over the environment
(table, then env var, then default); :meth:`Settings.from_environment` reads the
environment alone. Both parse, validate and clamp through the same code and
raise ``ValueError`` naming the offending variable, or its subclass
:class:`NotConfiguredError` when only required secrets are unset.
"""

from __future__ import annotations

from ._catalogue import (
    BOOTSTRAP_KEYS,
    CONFIG_KEYS,
    HIDDEN_KEYS,
    REINDEX_KEYS,
    SECRET_KEYS,
)
from ._loader import (
    app_db_path_from_env,
    current_settings,
    current_settings_or_placeholder,
    current_settings_with_version,
    load_settings,
)
from ._settings import (
    UNCONFIGURED_PLACEHOLDER,
    EffortDefaults,
    NotConfiguredError,
    ProviderDefaults,
    Settings,
    build_settings,
    build_settings_lenient,
    check_url_transport,
    default_efforts_for,
    default_models_for,
    missing_required,
)

# Re-exported for tests that reset the hot-load caches between cases; private,
# so absent from __all__. The redundant aliases mark the re-exports as
# intentional.
from ._loader import _SETTINGS_CACHE as _SETTINGS_CACHE
from ._loader import _UNCONFIGURED_CACHE as _UNCONFIGURED_CACHE

__all__ = [
    "BOOTSTRAP_KEYS",
    "CONFIG_KEYS",
    "HIDDEN_KEYS",
    "REINDEX_KEYS",
    "SECRET_KEYS",
    "UNCONFIGURED_PLACEHOLDER",
    "EffortDefaults",
    "NotConfiguredError",
    "ProviderDefaults",
    "Settings",
    "app_db_path_from_env",
    "build_settings",
    "build_settings_lenient",
    "check_url_transport",
    "current_settings",
    "current_settings_or_placeholder",
    "current_settings_with_version",
    "default_efforts_for",
    "default_models_for",
    "load_settings",
    "missing_required",
]
