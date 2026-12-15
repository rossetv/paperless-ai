"""Settings logic behind :mod:`search.settings_routes`, free of HTTP and DB.

- :func:`view_settings` resolves each key's effective value and its source.
- :func:`validate_change_set` rejects an invalid change before it is written.
- :func:`reindex_required` reports whether a change needs a full re-index.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from appdb.config import BLANK_IS_A_VALUE, check_storable
from common.config import (
    CONFIG_KEYS,
    REINDEX_KEYS,
    SECRET_KEYS,
    build_settings,
    check_url_transport,
)

# Where a key's effective value came from, in precedence order.
ValueSource = Literal["database", "environment", "default"]

# Per-step provider keys: a step may only select a provider whose connection
# is configured.
_STEP_PROVIDER_KEYS = (
    "OCR_PROVIDER",
    "CLASSIFY_PROVIDER",
    "SEARCH_PLANNER_PROVIDER",
    "SEARCH_JUDGE_PROVIDER",
    "SEARCH_ANSWER_PROVIDER",
    "EMBEDDING_PROVIDER",
)

# Plain step names for provider guard messages, as the settings screen shows them.
_STEP_LABELS = {
    "OCR_PROVIDER": "OCR",
    "CLASSIFY_PROVIDER": "Classification",
    "SEARCH_PLANNER_PROVIDER": "Search planner",
    "SEARCH_JUDGE_PROVIDER": "Relevance judge",
    "SEARCH_ANSWER_PROVIDER": "Search answer",
    "EMBEDDING_PROVIDER": "Embeddings",
}


def _step_names(keys: list[str]) -> str:
    return ", ".join(_STEP_LABELS[k] for k in keys)


# Coded defaults come from building Settings with placeholder secrets, so the
# builder parses every other key's default without real credentials.
_SENTINEL = "__defaults_probe__"

_defaults_instance = build_settings(
    {
        "PAPERLESS_TOKEN": _SENTINEL,
        "OPENAI_API_KEY": _SENTINEL,
    }
)


def _as_config_str(raw: object) -> str | None:
    """Render a built setting value in config-table string form."""
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if isinstance(raw, list):
        return ", ".join(str(item) for item in raw)
    if raw is None:
        return None
    return str(raw)


def _settings_to_str_map() -> dict[str, str | None]:
    """Map each config key to its coded default in config-table string form.

    Secrets map to ``None``: their placeholder values are not real defaults.
    """
    result: dict[str, str | None] = {}
    for f in dataclasses.fields(_defaults_instance):
        key = f.name
        if key not in CONFIG_KEYS:
            # Bootstrap keys and REFUSAL_MARK are not configurable.
            continue
        if key in SECRET_KEYS:
            result[key] = None
            continue
        result[key] = _as_config_str(getattr(_defaults_instance, key))
    return result


#: ``None`` for secret keys and optional keys whose default is ``None``.
_CODED_DEFAULTS: dict[str, str | None] = _settings_to_str_map()

# Step keys whose default depends on other settings: a provider falls back to
# LLM_PROVIDER (the judge's to the planner's), and a model or effort to the
# default of its step's resolved provider.
_RESOLVED_DEFAULT_KEYS = (
    "OCR_PROVIDER",
    "CLASSIFY_PROVIDER",
    "SEARCH_PLANNER_PROVIDER",
    "SEARCH_JUDGE_PROVIDER",
    "SEARCH_ANSWER_PROVIDER",
    "OCR_MODELS",
    "CLASSIFY_MODELS",
    "SEARCH_PLANNER_MODEL",
    "SEARCH_JUDGE_MODEL",
    "SEARCH_ANSWER_MODEL",
    "OCR_REASONING_EFFORT",
    "CLASSIFY_REASONING_EFFORT",
    "SEARCH_PLANNER_REASONING_EFFORT",
    "SEARCH_JUDGE_REASONING_EFFORT",
    "SEARCH_ANSWER_REASONING_EFFORT",
)

# Fills missing secrets when building Settings only to validate other keys:
# an instance may not have its secrets configured yet.
_VALIDATION_SENTINEL = "__validation_placeholder__"


def _merged_for_build(
    *,
    config_table: Mapping[str, str],
    environ: Mapping[str, str],
    changes: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Layer *changes* over the config table over the environment, inject secret
    sentinels, and return a mapping ready for :func:`build_settings`."""
    # A blank environment value is unset (compose passes unset secrets as ""),
    # except for keys where blank is a real value.
    merged: dict[str, str] = {
        k: v for k, v in environ.items() if v.strip() or k in BLANK_IS_A_VALUE
    }
    merged.update(config_table)
    if changes:
        merged.update(changes)
    for req in SECRET_KEYS:
        merged.setdefault(req, _VALIDATION_SENTINEL)
    return merged


def _layered(
    key: str,
    changes: Mapping[str, str],
    config_table: Mapping[str, str],
    environ: Mapping[str, str],
) -> str:
    """Return *key* from the first layer that holds it, else ``""``."""
    for layer in (changes, config_table, environ):
        if key in layer:
            return layer[key]
    return ""


def _is_openai_embedding_model(model: str) -> bool:
    """Whether *model* names an OpenAI embedding model (``text-embedding-*``)."""
    return model.startswith("text-embedding-")


@dataclass(frozen=True, slots=True)
class SettingView:
    """One config key as the Settings screen sees it.

    Attributes:
        effective_value: The ``config``-table value, else the non-blank
            environment value (a blank one only for keys in
            ``BLANK_IS_A_VALUE``), else ``None`` when only the coded default
            applies.
        default_value: The default as a string, or ``None`` for secrets and
            keys whose default is ``None``.
    """

    key: str
    effective_value: str | None
    source: ValueSource
    is_secret: bool
    default_value: str | None


def _resolved_defaults(
    *, config_table: Mapping[str, str], environ: Mapping[str, str]
) -> dict[str, str | None]:
    """Return what each step key would resolve to if it were unset now.

    Each key is resolved by :func:`build_settings` itself on the current
    settings minus that key, so the rules live in one place. A key whose build
    fails keeps its coded default.
    """
    merged = _merged_for_build(config_table=config_table, environ=environ)
    # The parser coerces the legacy "minimal" effort to "none" with a warning;
    # coerce it here so these extra builds do not repeat that warning.
    merged = {
        k: "none"
        if k.endswith("_REASONING_EFFORT") and v.strip().lower() == "minimal"
        else v
        for k, v in merged.items()
    }
    defaults: dict[str, str | None] = {}
    for key in _RESOLVED_DEFAULT_KEYS:
        without = {k: v for k, v in merged.items() if k != key}
        try:
            defaults[key] = _as_config_str(getattr(build_settings(without), key))
        except ValueError:
            defaults[key] = _CODED_DEFAULTS.get(key)
    return defaults


def view_settings(
    *,
    config_table: Mapping[str, str],
    environ: Mapping[str, str],
) -> list[SettingView]:
    """Return one :class:`SettingView` per config key, in sorted key order.

    A step's provider, model and effort report the default the server would
    resolve now; every other key reports its coded default.
    """
    defaults = {
        **_CODED_DEFAULTS,
        **_resolved_defaults(config_table=config_table, environ=environ),
    }
    views: list[SettingView] = []
    for key in sorted(CONFIG_KEYS):
        if key in config_table:
            value: str | None = config_table[key]
            source: ValueSource = "database"
        elif key in environ and (environ[key].strip() or key in BLANK_IS_A_VALUE):
            value = environ[key]
            source = "environment"
        else:
            value = None
            source = "default"
        views.append(
            SettingView(
                key=key,
                effective_value=value,
                source=source,
                is_secret=key in SECRET_KEYS,
                default_value=defaults.get(key),
            )
        )
    return views


def validate_change_set(
    *,
    changes: Mapping[str, str],
    config_table: Mapping[str, str],
    environ: Mapping[str, str],
) -> set[str]:
    """Validate a proposed change and return the keys whose value differs.

    Every key must be known, and the result must build a valid
    :class:`Settings`, so a value that would stop a daemon from booting is
    rejected before it is written.

    Raises:
        ValueError: Naming the unknown key or the invalid value.
    """
    unknown = set(changes) - set(CONFIG_KEYS)
    if unknown:
        raise ValueError(f"unknown configuration key(s): {', '.join(sorted(unknown))}")
    for key, value in changes.items():
        check_storable(key, value)

    merged = _merged_for_build(
        config_table=config_table, environ=environ, changes=changes
    )
    # Read with the same precedence as the build, so a key saved or sent blank
    # counts as missing rather than falling back to one further down.
    raw_anthropic_key = _layered(
        "ANTHROPIC_API_KEY", changes, config_table, environ
    ).strip()
    if not raw_anthropic_key:
        # The build would refuse a step on Anthropic with its own message; the
        # guard below says where to add the key instead.
        merged["ANTHROPIC_API_KEY"] = _VALIDATION_SENTINEL
    after = build_settings(merged)
    # build_settings checks OLLAMA_BASE_URL only while a step uses Ollama;
    # check a saved one now, rather than when Ollama is later selected.
    if "OLLAMA_BASE_URL" in changes:
        check_url_transport(merged, "OLLAMA_BASE_URL")

    # Ollama cannot serve an OpenAI embedding model. Saving
    # EMBEDDING_PROVIDER=ollama with the default model would wipe the index
    # and then fail to re-embed, leaving search broken.
    if after.EMBEDDING_PROVIDER == "ollama" and _is_openai_embedding_model(
        after.EMBEDDING_MODEL
    ):
        raise ValueError(
            f"EMBEDDING_MODEL '{after.EMBEDDING_MODEL}' is an OpenAI model and "
            "cannot run on Ollama. Switching embeddings to Ollama wipes and "
            "rebuilds the whole index, so set EMBEDDING_MODEL to a local "
            "embedding model and EMBEDDING_DIMENSIONS to its width in the same "
            "save."
        )

    # A step may only select a provider whose connection is configured. Check
    # the raw merged source, not ``after``: the builder defaults
    # OLLAMA_BASE_URL to localhost and OPENAI_API_KEY holds a placeholder.
    raw_ollama_url = (merged.get("OLLAMA_BASE_URL") or "").strip()
    ollama_steps = [k for k in _STEP_PROVIDER_KEYS if getattr(after, k) == "ollama"]
    if ollama_steps and not raw_ollama_url:
        raise ValueError(
            "Configure OLLAMA_BASE_URL under Connections before using Ollama "
            f"for: {_step_names(ollama_steps)}."
        )
    # The OpenAI guard fires only when the change set selects OpenAI, so an
    # unrelated save never has to re-supply the masked OPENAI_API_KEY.
    raw_openai_key = (
        changes.get("OPENAI_API_KEY")
        or config_table.get("OPENAI_API_KEY")
        or environ.get("OPENAI_API_KEY")
        or ""
    ).strip()
    openai_selected = [k for k in _STEP_PROVIDER_KEYS if changes.get(k) == "openai"]
    if openai_selected and not raw_openai_key:
        raise ValueError(
            "Configure OPENAI_API_KEY under Connections before using OpenAI "
            f"for: {_step_names(openai_selected)}."
        )

    # This guard looks at the resulting providers, so clearing the key while a
    # step still uses Anthropic is refused too.
    anthropic_steps = [
        k for k in _STEP_PROVIDER_KEYS if getattr(after, k) == "anthropic"
    ]
    if anthropic_steps and not raw_anthropic_key:
        raise ValueError(
            "Add your Anthropic API key under Connections before using "
            f"Anthropic for: {_step_names(anthropic_steps)}."
        )

    changed: set[str] = set()
    for key, new_value in changes.items():
        if key in config_table:
            current: str | None = config_table[key]
        else:
            current = environ.get(key)
        if new_value != current:
            changed.add(key)
    return changed


def reindex_required(
    *,
    changes: Mapping[str, str],
    config_table: Mapping[str, str],
    environ: Mapping[str, str],
) -> bool:
    """Return whether applying *changes* makes the existing index stale.

    True exactly when the resolved value of a
    :data:`common.config.REINDEX_KEYS` setting moves. The comparison is on the
    built :class:`~common.config.Settings`, not the raw keys, so a change that
    moves a re-index value indirectly is caught too.
    """
    before = build_settings(
        _merged_for_build(config_table=config_table, environ=environ)
    )
    after = build_settings(
        _merged_for_build(config_table=config_table, environ=environ, changes=changes)
    )
    return any(getattr(before, key) != getattr(after, key) for key in REINDEX_KEYS)
