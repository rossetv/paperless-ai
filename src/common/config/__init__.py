"""Configuration for every daemon and the search server.

:func:`load_settings` layers the ``app.db`` config table over the environment
(table, then env var, then default); :meth:`Settings.from_environment` reads the
environment alone. Both parse, validate and clamp through the same code and
raise ``ValueError`` naming the offending variable.
"""

from __future__ import annotations

from ._catalogue import BOOTSTRAP_KEYS, CONFIG_KEYS, REINDEX_KEYS, SECRET_KEYS
from ._loader import (
    app_db_path_from_env,
    current_settings,
    current_settings_with_version,
    load_settings,
)
from ._settings import (
    EffortDefaults,
    ProviderDefaults,
    Settings,
    build_settings,
    check_url_transport,
    default_efforts_for,
    default_models_for,
)

# Re-exported for tests that reset the hot-load cache between cases; private, so
# absent from __all__. The redundant alias marks the re-export as intentional.
from ._loader import _SETTINGS_CACHE as _SETTINGS_CACHE

__all__ = [
    "BOOTSTRAP_KEYS",
    "CONFIG_KEYS",
    "REINDEX_KEYS",
    "SECRET_KEYS",
    "EffortDefaults",
    "ProviderDefaults",
    "Settings",
    "app_db_path_from_env",
    "build_settings",
    "check_url_transport",
    "current_settings",
    "current_settings_with_version",
    "default_efforts_for",
    "default_models_for",
    "load_settings",
]
